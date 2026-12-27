import json
import logging
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func
from sqlalchemy.orm import Session

from src.api.crm.factory import CrmClientFactory
from src.api.crm.hashing import hash_pii
from src.api.crm.models import CrmError
from src.api.crm.protocols import CrmCredentialProvider
from src.api.models import CrmContactExtract, CrmPullRun, CrmSettings, User

logger = logging.getLogger(__name__)

# Cloud Run request timeout (60 seconds) plus a grace period.
INTERRUPTED_AFTER = timedelta(seconds=90)


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


class CrmPullService:
    def __init__(self, factory: CrmClientFactory, credentials: CrmCredentialProvider, db_session: Session):
        self._factory = factory
        self._credentials = credentials
        self._db = db_session

    def _lock_settings(self, settings_id: int) -> CrmSettings:
        return (
            self._db.query(CrmSettings)
            .filter(CrmSettings.id == settings_id)
            .populate_existing()
            .with_for_update()
            .one()
        )

    def _lock_run(self, run_id: int) -> CrmPullRun:
        return self._db.query(CrmPullRun).filter(CrmPullRun.id == run_id).populate_existing().with_for_update().one()

    def expire_interrupted(self, organization_id: int) -> None:
        self._expire_interrupted(organization_id)

    def _expire_interrupted(self, organization_id: int) -> None:
        cutoff = _now() - INTERRUPTED_AFTER
        stale = (
            self._db.query(CrmPullRun.id, CrmPullRun.crm_settings_id)
            .filter(
                CrmPullRun.organization_id == organization_id,
                CrmPullRun.status == 'running',
                CrmPullRun.started_at < cutoff,
            )
            .order_by(CrmPullRun.id)
            .all()
        )
        for run_id, settings_id in stale:
            settings = self._lock_settings(settings_id) if settings_id is not None else None
            run = self._lock_run(run_id)
            if run.status != 'running':
                continue
            now = _now()
            run.status = 'failed'
            run.finished_at = now
            run.error_code = 'CRM_INTERRUPTED'
            run.error_message = 'The CRM pull was interrupted. Try again.'
            if settings is not None:
                newer = (
                    self._db.query(CrmPullRun.id)
                    .filter(CrmPullRun.crm_settings_id == settings.id, CrmPullRun.id > run.id)
                    .first()
                )
                if newer is None:
                    settings.last_pulled_at = now
                    settings.last_pull_status = 'failed'
                    settings.last_pull_error = run.error_message
                    if settings.status != 'disabled':
                        settings.status = 'error'
                    settings.updated_at = now
        if stale:
            self._db.commit()

    def pull(self, organization_id: int, user_id: int, provider: str | None = None) -> dict[str, Any]:
        self._expire_interrupted(organization_id)
        query = self._db.query(CrmSettings).filter(CrmSettings.organization_id == organization_id)
        if provider is not None:
            query = query.filter(CrmSettings.provider == provider)
        candidates = query.order_by(CrmSettings.id).all()
        settings = candidates[0] if len(candidates) == 1 else None

        initial_error: CrmError | None = None
        if not candidates:
            initial_error = CrmError('CRM_NOT_CONFIGURED', 'CRM is not configured for your organization.', 400)
        elif len(candidates) > 1:
            initial_error = CrmError('CRM_PROVIDER_REQUIRED', 'Choose which CRM to pull contacts from.', 400)

        if settings is not None:
            settings = self._lock_settings(settings.id)
            if settings.status == 'disabled':
                initial_error = CrmError('CRM_DISABLED', 'This CRM connection is disabled.', 400)
            else:
                active = (
                    self._db.query(CrmPullRun.id)
                    .filter(CrmPullRun.crm_settings_id == settings.id, CrmPullRun.status == 'running')
                    .first()
                )
                if active is not None:
                    initial_error = CrmError(
                        'CRM_PULL_IN_PROGRESS', 'A pull from this CRM is already in progress.', 409
                    )

        run = CrmPullRun(
            organization_id=organization_id,
            crm_settings_id=settings.id if settings is not None else None,
            provider=settings.provider if settings is not None else None,
            triggered_by_user_id=user_id,
            status='running',
            started_at=_now(),
            external_account_id=settings.external_account_id if settings is not None else None,
        )
        self._db.add(run)
        self._db.commit()
        run_id = run.id
        settings_id = run.crm_settings_id
        selected = run.provider

        try:
            if initial_error is not None:
                raise initial_error
            assert settings_id is not None and selected is not None
            credentials = self._credentials.get_credentials(organization_id, selected)
            if not credentials:
                raise CrmError('CRM_CREDENTIALS_MISSING', 'CRM credentials are missing.', 503)
            client = self._factory.create(selected, credentials)
            # Release the database connection while calling the external API.
            self._db.commit()

            account = client.fetch_account()
            settings = self._lock_settings(settings_id)
            if settings.external_account_id is not None and settings.external_account_id != account.account_id:
                raise CrmError(
                    'CRM_ACCOUNT_MISMATCH',
                    'The CRM credentials belong to a different account. Previously saved contacts were kept.',
                    409,
                )
            self._db.commit()

            contacts = client.fetch_contacts()

            settings = self._lock_settings(settings_id)
            run = self._lock_run(run_id)
            if run.status != 'running':
                raise CrmError('CRM_INTERRUPTED', 'The CRM pull was interrupted. Try again.', 504)
            if settings.status == 'disabled':
                raise CrmError('CRM_DISABLED', 'This CRM connection is disabled.', 400)
            if settings.external_account_id is not None and settings.external_account_id != account.account_id:
                raise CrmError(
                    'CRM_ACCOUNT_MISMATCH',
                    'The CRM credentials belong to a different account. Previously saved contacts were kept.',
                    409,
                )

            now = _now()
            self._db.execute(
                delete(CrmContactExtract).where(
                    CrmContactExtract.organization_id == organization_id, CrmContactExtract.provider == selected
                )
            )
            rows: dict[str, dict[str, Any]] = {}
            for contact in contacts:
                data = asdict(contact)
                data['tags'] = json.dumps(contact.tags)
                data['email_addresses'] = json.dumps(
                    list(dict.fromkeys(hash_pii(email) for email in contact.email_addresses if email.strip()))
                )
                phone = contact.primary_phone
                data['primary_phone'] = hash_pii(phone) if phone and phone.strip() else None
                data.update(
                    organization_id=organization_id,
                    provider=selected,
                    pull_run_id=run_id,
                    ingested_at=now,
                    pulled_at=now,
                    pulled_by_user_id=user_id,
                )
                rows[contact.contact_id] = data
            if rows:
                self._db.execute(CrmContactExtract.__table__.insert(), list(rows.values()))

            run.status = 'succeeded'
            run.finished_at = now
            run.contact_count = len(rows)
            run.external_account_id = account.account_id
            settings.external_account_id = account.account_id
            settings.external_account_name = account.account_name
            settings.status = 'connected'
            settings.last_pulled_at = now
            settings.last_pull_status = 'succeeded'
            settings.last_pull_error = None
            settings.updated_at = now
            self._db.commit()
            logger.info('CRM pull succeeded provider=%s count=%s', selected, len(rows))
            return {'provider': selected, 'contact_count': len(rows), 'pulled_at': _iso(now), 'pull_run_id': run_id}
        except Exception as exc:
            self._db.rollback()
            error = (
                exc
                if isinstance(exc, CrmError)
                else CrmError(
                    'CRM_PULL_FAILED', 'Could not pull CRM contacts. Previously saved contacts were kept.', 500
                )
            )
            logger.warning('CRM pull failed provider=%s code=%s', selected, error.code)
            self._record_failure(run_id, settings_id, error)
            raise error from None

    def _record_failure(self, run_id: int, settings_id: int | None, error: CrmError) -> None:
        settings = self._lock_settings(settings_id) if settings_id is not None else None
        run = self._lock_run(run_id)
        if run.status != 'running':
            self._db.commit()
            return
        now = _now()
        run.status = 'failed'
        run.finished_at = now
        run.error_code = error.code
        run.error_message = error.message
        # A rejected concurrent attempt must not overwrite the state of the active pull.
        if settings is not None and error.code != 'CRM_PULL_IN_PROGRESS':
            settings.last_pulled_at = now
            settings.last_pull_status = 'failed'
            settings.last_pull_error = error.message
            settings.updated_at = now
            if settings.status != 'disabled':
                settings.status = 'reauth_required' if error.code == 'CRM_CREDENTIALS_REJECTED' else 'error'
        self._db.commit()

    def _has_credentials(self, organization_id: int, provider: str) -> bool:
        check = getattr(self._credentials, 'has_credentials', None)
        if check is not None:
            return bool(check(organization_id, provider))
        return bool(self._credentials.get_credentials(organization_id, provider))

    def status(self, organization_id: int) -> list[dict[str, Any]]:
        self._expire_interrupted(organization_id)
        settings = (
            self._db.query(CrmSettings)
            .filter(CrmSettings.organization_id == organization_id)
            .order_by(CrmSettings.id)
            .all()
        )
        counts = dict(
            self._db.query(CrmContactExtract.provider, func.count())
            .filter(CrmContactExtract.organization_id == organization_id)
            .group_by(CrmContactExtract.provider)
            .all()
        )
        return [
            {
                'provider': item.provider,
                'provider_label': self._factory.label(item.provider),
                'credentials_configured': self._has_credentials(organization_id, item.provider),
                'status': item.status,
                'external_account_name': item.external_account_name,
                'contact_count': counts.get(item.provider, 0),
                'last_pulled_at': _iso(item.last_pulled_at),
                'last_pull_status': item.last_pull_status,
                'last_pull_error': item.last_pull_error,
            }
            for item in settings
        ]

    def history(self, organization_id: int, provider: str | None, page: int, per_page: int) -> dict[str, Any]:
        self._expire_interrupted(organization_id)
        query = (
            self._db.query(CrmPullRun, User.display_name)
            .join(User, User.id == CrmPullRun.triggered_by_user_id)
            .filter(CrmPullRun.organization_id == organization_id)
        )
        if provider is not None:
            query = query.filter(CrmPullRun.provider == provider)
        total = query.count()
        rows = (
            query.order_by(CrmPullRun.started_at.desc(), CrmPullRun.id.desc())
            .offset((page - 1) * per_page)
            .limit(per_page)
            .all()
        )
        return {
            'pulls': [
                {
                    'id': run.id,
                    'provider': run.provider,
                    'status': run.status,
                    'started_at': _iso(run.started_at),
                    'finished_at': _iso(run.finished_at),
                    'contact_count': run.contact_count,
                    'error_code': run.error_code,
                    'error_message': run.error_message,
                    'triggered_by_user_id': run.triggered_by_user_id,
                    'triggered_by': display_name,
                }
                for run, display_name in rows
            ],
            'page': page,
            'per_page': per_page,
            'total': total,
        }
