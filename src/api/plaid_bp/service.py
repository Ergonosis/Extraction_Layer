"""Plaid connect / exchange / disconnect / status / export business logic."""

from __future__ import annotations

import logging
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

import msgspec
from plaid.exceptions import ApiException
from plaid.model.accounts_get_request import AccountsGetRequest
from plaid.model.country_code import CountryCode
from plaid.model.institutions_get_by_id_request import InstitutionsGetByIdRequest
from plaid.model.item_get_request import ItemGetRequest
from plaid.model.item_public_token_exchange_request import ItemPublicTokenExchangeRequest
from plaid.model.item_remove_request import ItemRemoveRequest
from plaid.model.link_token_create_request import LinkTokenCreateRequest
from plaid.model.link_token_create_request_user import LinkTokenCreateRequestUser
from plaid.model.products import Products

from src.api.audit import audit
from src.api.crypto import decrypt_token, encrypt_token
from src.api.extensions import db
from src.api.integrations.service import ensure_provider_rows, serialize_integration
from src.api.models import Integration, PlaidCredential
from src.api.plaid_bp import secret_store
from src.api.plaid_bp.client import get_plaid_client
from src.plaid.extractors.plaid_ext import fetch_and_store

logger = logging.getLogger(__name__)

# Plaid error codes that mean the user must re-authenticate via Link.
_REAUTH_ERROR_CODES = frozenset({'ITEM_LOGIN_REQUIRED', 'PENDING_EXPIRATION', 'ITEM_LOCKED', 'USER_PERMISSION_REVOKED'})
_MASK_PREFIX = '••'


class PlaidServiceError(Exception):
    """Domain error with HTTP-friendly message + status."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _plaid_integration(*, user_id: int, organization_id: int) -> Integration:
    rows = ensure_provider_rows(user_id=user_id, organization_id=organization_id)
    for row in rows:
        if row.provider == 'plaid':
            return row
    raise PlaidServiceError('Plaid integration row missing', status_code=500)


def _find_card(integration: Integration, card_id: object) -> PlaidCredential:
    """Return one of the caller's own cards."""
    if not secret_store.is_valid_card_id(card_id):
        raise PlaidServiceError('invalid card_id')
    for cred in integration.plaid_credentials:
        if cred.card_id == card_id:
            return cred
    raise PlaidServiceError('Plaid card not found', status_code=404)


def _select_card(integration: Integration, card_id: object) -> PlaidCredential | None:
    """Resolve the target card; clients that omit card_id get the only card."""
    if card_id is not None:
        return _find_card(integration, card_id)
    cards = list(integration.plaid_credentials)
    if len(cards) > 1:
        raise PlaidServiceError('card_id is required when more than one Plaid card is linked')
    return cards[0] if cards else None


def _refresh_integration(integration: Integration) -> None:
    """Derive the integration's overall state from its cards."""
    cards = list(integration.plaid_credentials)
    if not cards:
        integration.status = 'not_connected'
        integration.connected_account = None
        integration.connected_at = None
    else:
        statuses = {cred.status for cred in cards}
        integration.status = next(s for s in ('connected', 'reauth_required', 'error') if s in statuses)
        integration.connected_account = ', '.join(c.institution_name or c.item_id for c in cards)[:255]
        integration.connected_at = cards[0].connected_at
    integration.updated_at = _utcnow()


def _validate_public_token(public_token: object) -> str:
    if not isinstance(public_token, str):
        raise PlaidServiceError('public_token is required')
    token = public_token.strip()
    if not token:
        raise PlaidServiceError('public_token is required')
    if len(token) > 512 or not token.startswith('public-'):
        raise PlaidServiceError('invalid public_token')
    return token


def _plaid_error_code(exc: ApiException) -> str | None:
    try:
        body = msgspec.json.decode(exc.body) if isinstance(exc.body, str) else (exc.body or {})
        code = body.get('error_code')
        return str(code) if code else None
    except Exception:
        return None


def _get_item(client, access_token: str) -> dict:
    data = client.item_get(ItemGetRequest(access_token=access_token)).to_dict()
    item = data.get('item') if isinstance(data, dict) else None
    return item if isinstance(item, dict) else {}


def _institution(client, access_token: str) -> tuple[str | None, str | None]:
    """Resolve institution (id, display name); never fail the exchange on metadata errors."""
    inst_id = None
    try:
        inst_id = _get_item(client, access_token).get('institution_id')
        if not inst_id:
            return None, None
        inst = client.institutions_get_by_id(
            InstitutionsGetByIdRequest(institution_id=inst_id, country_codes=[CountryCode('US')])
        ).to_dict()
        return inst_id, (inst.get('institution') or {}).get('name')
    except Exception:
        logger.exception('Failed to resolve Plaid institution name')
        return inst_id, None


def _account_summary(client, access_token: str) -> str | None:
    """Describe the linked accounts, e.g. 'Checking ••1234, Savings ••5678'. Sorted so it can be compared."""
    try:
        data = client.accounts_get(AccountsGetRequest(access_token=access_token)).to_dict()
        accounts = data.get('accounts') if isinstance(data, dict) else None
        if not isinstance(accounts, list):
            return None
        labels = []
        for account in accounts:
            name = account.get('name') or account.get('official_name') or 'Account'
            mask = account.get('mask')
            labels.append(f'{name} {_MASK_PREFIX}{mask}' if mask else str(name))
        return ', '.join(sorted(labels)) or None
    except Exception:
        logger.exception('Failed to resolve Plaid accounts')
        return None


def _is_duplicate(organization_id: int, institution_id: str | None, summary: str | None) -> bool:
    # Without account masks, matching names are too weak to call it a duplicate.
    if not institution_id or not summary or _MASK_PREFIX not in summary:
        return False
    match = (
        PlaidCredential.query.join(Integration, Integration.id == PlaidCredential.integration_id)
        .filter(
            Integration.organization_id == organization_id,
            PlaidCredential.institution_id == institution_id,
            PlaidCredential.account_summary == summary,
        )
        .first()
    )
    return match is not None


def _remove_item(client, access_token: str) -> None:
    try:
        client.item_remove(ItemRemoveRequest(access_token=access_token))
    except ApiException as exc:
        # Item may already be gone — still clear local state.
        logger.warning('Plaid item_remove failed (%s); clearing local credentials', _plaid_error_code(exc))


def create_link_token(*, user_id: int, organization_id: int, card_id: object = None) -> dict:
    """Create a Plaid Link token for a new card, or in update mode to repair an existing card."""
    from src.billing.entitlement import EntitlementError
    from src.billing.hooks import require_commercial_access

    try:
        require_commercial_access(organization_id, user_id=user_id)
    except EntitlementError as exc:
        raise PlaidServiceError(exc.user_message, status_code=403) from exc

    integration = _plaid_integration(user_id=user_id, organization_id=organization_id)
    cred = _find_card(integration, card_id) if card_id is not None else None
    client = get_plaid_client()

    params = {
        'client_name': 'Ergonosis Portal',
        'country_codes': [CountryCode('US')],
        'language': 'en',
        'user': LinkTokenCreateRequestUser(client_user_id=str(user_id)),
    }
    if cred is None:
        params['products'] = [Products('transactions')]
    else:
        params['access_token'] = decrypt_token(cred.access_token_enc)
    req = LinkTokenCreateRequest(**params)

    try:
        resp = client.link_token_create(req).to_dict()
    except ApiException as exc:
        code = _plaid_error_code(exc)
        logger.exception('Plaid link_token_create failed (%s)', code)
        if cred is not None and code in ('ITEM_NOT_FOUND', 'INVALID_ACCESS_TOKEN'):
            raise PlaidServiceError(
                'This card can no longer be reconnected. Disconnect it and add it again.', status_code=409
            ) from exc
        raise PlaidServiceError('Could not create Plaid Link token', status_code=502) from exc
    except RuntimeError as exc:
        raise PlaidServiceError(str(exc), status_code=503) from exc

    link_token = resp.get('link_token')
    if not link_token:
        raise PlaidServiceError('Plaid did not return a link_token', status_code=502)

    if not integration.plaid_credentials:
        integration.status = 'connecting'
        integration.updated_at = _utcnow()
        db.session.commit()
    audit(
        'plaid.connect.start',
        user_id=user_id,
        organization_id=organization_id,
        card_id=cred.card_id if cred is not None else None,
    )

    return {
        'link_token': link_token,
        'expiration': resp.get('expiration'),
        'integration': serialize_integration(integration),
    }


def exchange_public_token(*, user_id: int, organization_id: int, public_token: object) -> dict:
    """Exchange public_token → access_token and add a card. The DB stores only Fernet ciphertext."""
    from src.billing.entitlement import EntitlementError
    from src.billing.hooks import require_commercial_access

    try:
        require_commercial_access(organization_id, user_id=user_id)
    except EntitlementError as exc:
        raise PlaidServiceError(exc.user_message, status_code=403) from exc

    token = _validate_public_token(public_token)
    integration = _plaid_integration(user_id=user_id, organization_id=organization_id)

    try:
        client = get_plaid_client()
    except RuntimeError as exc:
        raise PlaidServiceError(str(exc), status_code=503) from exc

    try:
        exchange_resp = client.item_public_token_exchange(ItemPublicTokenExchangeRequest(public_token=token))
        access_token = exchange_resp['access_token']
        item_id = exchange_resp['item_id']
    except ApiException as exc:
        code = _plaid_error_code(exc)
        logger.exception('Plaid public_token exchange failed (%s)', code)
        if not integration.plaid_credentials:
            integration.status = 'error'
            integration.updated_at = _utcnow()
            db.session.commit()
        raise PlaidServiceError('Could not exchange Plaid public_token', status_code=502) from exc

    # Encrypt immediately — plaintext must never be written to the DB.
    access_token_enc = encrypt_token(access_token)
    institution_id, institution_name = _institution(client, access_token)
    summary = _account_summary(client, access_token)

    if _is_duplicate(organization_id, institution_id, summary):
        try:
            _remove_item(client, access_token)
        except Exception:
            logger.exception('Unexpected error removing duplicate Plaid item')
        if not integration.plaid_credentials:
            _refresh_integration(integration)
            db.session.commit()
        audit('plaid.connect.duplicate', user_id=user_id, organization_id=organization_id, item_id=item_id)
        raise PlaidServiceError('These accounts are already linked for your organization.', status_code=409)

    cred = PlaidCredential(
        access_token_enc=access_token_enc,
        item_id=item_id,
        institution_name=institution_name,
        institution_id=institution_id,
        account_summary=summary,
        status='connected',
        connected_at=_utcnow(),
    )
    integration.plaid_credentials.append(cred)
    _refresh_integration(integration)
    db.session.commit()
    card_id = cred.card_id
    audit('plaid.connect.success', user_id=user_id, organization_id=organization_id, item_id=item_id, card_id=card_id)

    secret_store.sync_card(cred.id, organization_id)
    return {'integration': serialize_integration(integration), 'card_id': card_id}


def disconnect(*, user_id: int, organization_id: int, card_id: object = None) -> dict:
    """Delete the pipeline secret, revoke at Plaid (best-effort), and delete the card."""
    integration = _plaid_integration(user_id=user_id, organization_id=organization_id)
    cred = _select_card(integration, card_id)
    if cred is not None:
        cred = secret_store.lock_card(cred.id)

    removed_card_id = None
    if cred is not None:
        removed_card_id = cred.card_id
        try:
            secret_store.delete_card_token(organization_id, cred.card_id)
        except secret_store.SecretStoreError as exc:
            db.session.rollback()
            logger.error(
                'Plaid card secret delete failed for org %s card %s: %s', organization_id, removed_card_id, exc
            )
            raise PlaidServiceError('Could not disconnect this card. Please try again.', status_code=503) from exc

        try:
            client = get_plaid_client()
            _remove_item(client, decrypt_token(cred.access_token_enc))
        except RuntimeError:
            logger.warning('Plaid not configured during disconnect; clearing local only')
        except Exception:
            logger.exception('Unexpected error during Plaid disconnect revoke')

        integration.plaid_credentials.remove(cred)

    _refresh_integration(integration)
    db.session.commit()
    audit('plaid.disconnect', user_id=user_id, organization_id=organization_id, card_id=removed_card_id)

    return {'integration': serialize_integration(integration)}


def cancel_connect(*, user_id: int, organization_id: int) -> dict:
    """Abandon an in-progress Link flow.

    Only clears `connecting` when no credential exists — never wipes a
    completed connection.
    """
    integration = _plaid_integration(user_id=user_id, organization_id=organization_id)

    if not integration.plaid_credentials and integration.status == 'connecting':
        _refresh_integration(integration)
        db.session.commit()

    return {'integration': serialize_integration(integration)}


def _check_card(client, cred: PlaidCredential) -> None:
    try:
        access_token = decrypt_token(cred.access_token_enc)
        item = _get_item(client, access_token)
    except ApiException as exc:
        code = _plaid_error_code(exc)
        if code in _REAUTH_ERROR_CODES:
            cred.status = 'reauth_required'
        else:
            logger.exception('Plaid item_get failed (%s)', code)
            cred.status = 'error'
        return
    except Exception:
        logger.exception('Unexpected error during Plaid status check')
        cred.status = 'error'
        return

    # /item/get usually reports a broken login inside a successful response.
    error = item.get('error')
    if isinstance(error, dict) and error.get('error_code') in _REAUTH_ERROR_CODES:
        cred.status = 'reauth_required'
        return
    cred.status = 'connected'

    # Fill in metadata for cards linked before multi-card support.
    if not cred.institution_id and item.get('institution_id'):
        cred.institution_id = item['institution_id']
        cred.account_summary = cred.account_summary or _account_summary(client, access_token)


def check_status(*, user_id: int, organization_id: int) -> dict:
    """Call Plaid item_get for every card; surface reauth_required without returning tokens."""
    integration = _plaid_integration(user_id=user_id, organization_id=organization_id)

    if not integration.plaid_credentials:
        if integration.status not in ('not_connected', 'connecting', 'error'):
            _refresh_integration(integration)
            db.session.commit()
        return {'integration': serialize_integration(integration)}

    try:
        client = get_plaid_client()
    except RuntimeError as exc:
        raise PlaidServiceError(str(exc), status_code=503) from exc

    for cred in integration.plaid_credentials:
        _check_card(client, cred)
    _refresh_integration(integration)
    db.session.commit()

    secret_store.sync_pending_cards(organization_id, integration_id=integration.id)
    return {'integration': serialize_integration(integration)}


def _parse_optional_date(value: object, field: str) -> date | None:
    if value is None or value == '':
        return None
    if not isinstance(value, str):
        raise PlaidServiceError(f'{field} must be an ISO date string (YYYY-MM-DD)')
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise PlaidServiceError(f'{field} must be an ISO date string (YYYY-MM-DD)') from exc


def run_export(
    *,
    user_id: int,
    organization_id: int,
    start_date: object = None,
    end_date: object = None,
    window_days: object = None,
    account_filter: object = None,
    card_id: object = None,
) -> dict:
    """Decrypt Plaid token in-memory and call legacy ``fetch_and_store``.

    Never returns or logs the access token.
    """
    from src.billing.entitlement import EntitlementError
    from src.billing.hooks import record_export_usage, require_commercial_access

    try:
        require_commercial_access(organization_id, user_id=user_id)
    except EntitlementError as exc:
        raise PlaidServiceError(exc.user_message, status_code=403) from exc

    integration = _plaid_integration(user_id=user_id, organization_id=organization_id)
    cred = _select_card(integration, card_id)
    if cred is None or cred.status not in ('connected', 'reauth_required'):
        raise PlaidServiceError('Connect Plaid before exporting transactions', status_code=400)

    parsed_start = _parse_optional_date(start_date, 'start_date')
    parsed_end = _parse_optional_date(end_date, 'end_date')

    parsed_window: int | None = None
    if window_days is not None and window_days != '':
        try:
            parsed_window = int(window_days)
        except (TypeError, ValueError) as exc:
            raise PlaidServiceError('window_days must be an integer') from exc
        if parsed_window <= 0:
            raise PlaidServiceError('window_days must be greater than 0')

    # Write under a request-scoped temp dir so multi-instance Cloud Run does not
    # depend on sticky local disk paths. Response returns JSON payload, not a path.
    try:
        client = get_plaid_client()
        access_token = decrypt_token(cred.access_token_enc)
        with tempfile.TemporaryDirectory(prefix='plaid-export-') as tmp_dir:
            file_path = fetch_and_store(
                client,
                access_token,
                item_id=cred.item_id,
                start_date=parsed_start,
                end_date=parsed_end,
                window_days=parsed_window,
                account_filter=account_filter,
                output_dir=tmp_dir,
            )
            path = Path(file_path)
            export_payload = msgspec.json.decode(path.read_bytes())
            filename = path.name
    except RuntimeError as exc:
        raise PlaidServiceError(str(exc), status_code=503) from exc
    except ValueError as exc:
        raise PlaidServiceError(str(exc), status_code=400) from exc
    except ApiException as exc:
        code = _plaid_error_code(exc)
        if code in _REAUTH_ERROR_CODES:
            cred.status = 'reauth_required'
            _refresh_integration(integration)
            db.session.commit()
            raise PlaidServiceError('Plaid re-authentication required', status_code=401) from exc
        logger.exception('Plaid export failed (%s)', code)
        raise PlaidServiceError('Plaid export failed', status_code=502) from exc
    except Exception as exc:
        logger.exception('Unexpected error during Plaid export')
        raise PlaidServiceError('Plaid export failed', status_code=502) from exc

    audit('plaid.export', user_id=user_id, organization_id=organization_id, item_id=cred.item_id, filename=filename)
    record_export_usage(organization_id, source='plaid')
    return {
        'filename': filename,
        'item_id': cred.item_id,
        'export': export_payload,
        'integration': serialize_integration(integration),
    }
