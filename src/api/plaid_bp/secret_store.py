"""Sync per-card Plaid tokens to GCP Secret Manager for the unification pipeline.

The name, labels, and payload format are a contract with the Unification Layer.
The portal only creates, writes, and deletes these secrets; it never reads them.
"""

from __future__ import annotations

import base64
import logging
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from src.api.crypto import decrypt_token
from src.api.extensions import db
from src.api.models import Integration, PlaidCredential
from src.env import env_bool, env_config

logger = logging.getLogger(__name__)

_API = 'https://secretmanager.googleapis.com/v1'
_TIMEOUT = 5
_RETRY_BUDGET_SECONDS = 10
_CARD_ID = re.compile(r'[0-9a-f]{32}')


class SecretStoreError(Exception):
    """Secret Manager call failed. Messages never include token material."""


def sync_enabled() -> bool:
    return env_bool('PLAID_SECRET_SYNC_ENABLED', default=env_config['APP_ENV'] == 'prod')


def is_valid_card_id(card_id: object) -> bool:
    return isinstance(card_id, str) and _CARD_ID.fullmatch(card_id) is not None


def secret_name(organization_id: int, card_id: str) -> str:
    if not is_valid_card_id(card_id):
        raise SecretStoreError('invalid card_id')
    return f'PLAID_CARD_TOKEN__ORG_{int(organization_id)}__CARD_{card_id}'


@contextmanager
def _client() -> Iterator:
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    try:
        credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
        with AuthorizedSession(credentials, max_refresh_attempts=1, refresh_timeout=_TIMEOUT) as client:
            yield client
    except SecretStoreError:
        raise
    except Exception as exc:
        raise SecretStoreError(f'Secret Manager request failed ({type(exc).__name__})') from None


def _project_url() -> str:
    return f'{_API}/projects/{env_config["GCP_PROJECT_ID"]}/secrets'


def _expect(response, action: str, *allowed: int) -> None:
    if response.status_code not in allowed:
        raise SecretStoreError(f'Secret Manager {action} failed (HTTP {response.status_code})')


def write_card_token(organization_id: int, card_id: str, access_token: str) -> None:
    """Create the card's secret if needed and add the token as its latest version."""
    name = secret_name(organization_id, card_id)
    base = _project_url()
    with _client() as client:
        created = client.post(
            base,
            params={'secretId': name},
            json={
                'replication': {'automatic': {}},
                'labels': {'kind': 'plaid-card-token', 'org_id': str(int(organization_id))},
            },
            timeout=_TIMEOUT,
        )
        _expect(created, 'create', 200, 409)  # 409: left over from an interrupted attempt
        added = client.post(
            f'{base}/{name}:addVersion',
            json={'payload': {'data': base64.b64encode(access_token.encode('utf-8')).decode('ascii')}},
            timeout=_TIMEOUT,
        )
        _expect(added, 'add version', 200)


def delete_card_token(organization_id: int, card_id: str) -> None:
    """Delete the card's secret. A missing secret counts as deleted."""
    if not sync_enabled():
        return
    name = secret_name(organization_id, card_id)
    with _client() as client:
        _expect(client.delete(f'{_project_url()}/{name}', timeout=_TIMEOUT), 'delete', 200, 404)


def lock_card(credential_id: int) -> PlaidCredential | None:
    """Lock a card row so a sync cannot recreate a secret that is being deleted."""
    return PlaidCredential.query.filter_by(id=credential_id).populate_existing().with_for_update().one_or_none()


def sync_card(credential_id: int, organization_id: int) -> bool:
    """Write one pending card's token. Commits. Returns False when the write failed."""
    if not sync_enabled():
        return True
    cred = lock_card(credential_id)
    if cred is None or cred.pipeline_synced_at is not None:
        db.session.commit()
        return True
    card_id = cred.card_id
    try:
        write_card_token(organization_id, card_id, decrypt_token(cred.access_token_enc))
    except Exception as exc:
        db.session.rollback()
        detail = str(exc) if isinstance(exc, SecretStoreError) else type(exc).__name__
        logger.warning('Plaid card sync failed for org %s card %s: %s', organization_id, card_id, detail)
        return False
    cred.pipeline_synced_at = datetime.now(UTC)
    db.session.commit()
    return True


def sync_pending_cards(organization_id: int, *, integration_id: int | None = None) -> None:
    """Best-effort retry of unsynced cards. Never raises."""
    if not sync_enabled():
        return
    try:
        query = (
            db.session.query(PlaidCredential.id)
            .join(Integration, Integration.id == PlaidCredential.integration_id)
            .filter(Integration.organization_id == organization_id, PlaidCredential.pipeline_synced_at.is_(None))
        )
        if integration_id is not None:
            query = query.filter(PlaidCredential.integration_id == integration_id)
        deadline = time.monotonic() + _RETRY_BUDGET_SECONDS
        for (credential_id,) in query.order_by(PlaidCredential.id).all():
            if time.monotonic() > deadline or not sync_card(credential_id, organization_id):
                break
    except Exception as exc:
        db.session.rollback()
        logger.warning('Plaid card sync retry failed for org %s (%s)', organization_id, type(exc).__name__)
