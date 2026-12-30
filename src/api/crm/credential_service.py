from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.api.audit import audit
from src.api.crm.factory import CrmClientFactory
from src.api.crm.models import CrmError
from src.api.crm.pull_service import CrmPullService
from src.api.crypto import encrypt_token
from src.api.models import CrmCredential, CrmPullRun, CrmSettings, Organization

MAX_TOKEN_LENGTH = 4096


class CrmCredentialService:
    def __init__(self, factory: CrmClientFactory, db_session: Session, pulls: CrmPullService):
        self._factory = factory
        self._db = db_session
        self._pulls = pulls

    def _lock(self, organization_id: int, provider: str) -> CrmSettings | None:
        # Serialize credential changes, including concurrent first-time setup.
        self._db.query(Organization).filter(Organization.id == organization_id).with_for_update().one()
        settings = (
            self._db.query(CrmSettings)
            .filter(CrmSettings.organization_id == organization_id, CrmSettings.provider == provider)
            .populate_existing()
            .with_for_update()
            .one_or_none()
        )
        if settings is not None:
            active = (
                self._db.query(CrmPullRun.id)
                .filter(CrmPullRun.crm_settings_id == settings.id, CrmPullRun.status == 'running')
                .first()
            )
            if active is not None:
                raise CrmError(
                    'CRM_PULL_IN_PROGRESS',
                    'A pull from this CRM is in progress. Change the token after the pull finishes.',
                    409,
                )
        return settings

    @staticmethod
    def _check_account(settings: CrmSettings | None, account_id: str) -> None:
        if (
            settings is not None
            and settings.external_account_id is not None
            and settings.external_account_id != account_id
        ):
            raise CrmError(
                'CRM_ACCOUNT_MISMATCH',
                'The CRM credentials belong to a different account. Previously saved contacts were kept.',
                409,
            )

    def save(self, organization_id: int, user_id: int, provider: str, token: Any) -> dict[str, Any]:
        if not isinstance(token, str):
            raise CrmError('CRM_INVALID_TOKEN', 'Enter a CRM access token.', 400)
        token = token.strip()
        if not token:
            raise CrmError('CRM_INVALID_TOKEN', 'Enter a CRM access token.', 400)
        if len(token) > MAX_TOKEN_LENGTH or any(ord(char) < 33 or ord(char) > 126 for char in token):
            raise CrmError('CRM_INVALID_TOKEN', 'Enter a valid CRM access token.', 400)

        verifier = self._factory.create_verifier(provider, token)
        try:
            self._pulls.expire_interrupted(organization_id)
            existing = (
                self._db.query(CrmSettings)
                .filter(CrmSettings.organization_id == organization_id, CrmSettings.provider == provider)
                .one_or_none()
            )
            if existing is not None:
                active = (
                    self._db.query(CrmPullRun.id)
                    .filter(CrmPullRun.crm_settings_id == existing.id, CrmPullRun.status == 'running')
                    .first()
                )
                if active is not None:
                    raise CrmError(
                        'CRM_PULL_IN_PROGRESS',
                        'A pull from this CRM is in progress. Change the token after the pull finishes.',
                        409,
                    )
            self._db.commit()

            account = verifier.verify().account
            settings = self._lock(organization_id, provider)
            self._check_account(settings, account.account_id)
            try:
                encrypted = encrypt_token(token)
            except Exception:
                raise CrmError('CRM_ENCRYPTION_FAILED', 'Could not securely save the CRM token.', 503) from None

            now = datetime.now(UTC)
            if settings is None:
                settings = CrmSettings(
                    organization_id=organization_id, provider=provider, status='connected', auth_type='personal_token'
                )
                self._db.add(settings)
                self._db.flush()

            settings.auth_type = 'personal_token'
            settings.credential_ref = None
            settings.external_account_id = account.account_id
            settings.external_account_name = account.account_name
            if settings.status != 'disabled':
                settings.status = 'connected'
            settings.last_pull_error = None
            settings.updated_at = now

            credential = self._db.get(CrmCredential, settings.id, populate_existing=True)
            if credential is None:
                credential = CrmCredential(
                    crm_settings_id=settings.id, access_token_enc=encrypted, updated_at=now, updated_by_user_id=user_id
                )
                self._db.add(credential)
            else:
                credential.access_token_enc = encrypted
                credential.updated_at = now
                credential.updated_by_user_id = user_id
            self._db.commit()
        except IntegrityError:
            self._db.rollback()
            raise CrmError('CRM_CONFLICT', 'The CRM settings changed. Try again.', 409) from None
        except CrmError:
            self._db.rollback()
            raise
        except Exception:
            self._db.rollback()
            raise CrmError('CRM_SAVE_FAILED', 'Could not save the CRM token.', 500) from None

        audit('crm.credentials.saved', user_id=user_id, organization_id=organization_id, provider=provider)
        return {'provider': provider, 'credentials_configured': True}

    def remove(self, organization_id: int, user_id: int, provider: str) -> dict[str, Any]:
        try:
            self._pulls.expire_interrupted(organization_id)
            settings = self._lock(organization_id, provider)
            if settings is None:
                raise CrmError('CRM_NOT_CONFIGURED', 'CRM is not configured for this organization.', 404)
            credential = self._db.get(CrmCredential, settings.id, populate_existing=True)
            if credential is not None:
                self._db.delete(credential)
            settings.credential_ref = None
            settings.updated_at = datetime.now(UTC)
            self._db.commit()
        except Exception:
            self._db.rollback()
            raise

        audit('crm.credentials.removed', user_id=user_id, organization_id=organization_id, provider=provider)
        return {'provider': provider, 'credentials_configured': False}
