"""Plaid API client factory (mirrors src/plaid/extractors/plaid_ext.PlaidExtractor)."""

from __future__ import annotations

from flask import current_app

import plaid


def get_plaid_client():
    """Build a PlaidApi from app config. Raises RuntimeError if unset."""
    client_id = (current_app.config.get('EXTRACTION_PORTAL_PLAID_CLIENT_ID') or '').strip()
    secret = (current_app.config.get('PLAID_SECRET') or '').strip()
    env = (current_app.config.get('PLAID_ENV') or 'sandbox').strip().lower()

    if not client_id or not secret:
        raise RuntimeError(
            'Plaid is not configured (set EXTRACTION_PORTAL_PLAID_CLIENT_ID and '
            'EXTRACTION_PORTAL_PLAID_SANDBOX_SECRET/EXTRACTION_PORTAL_PLAID_PRODUCTION_SECRET '
            'according to PLAID_ENV)'
        )

    # lazy import to speed up unit test
    from plaid.api import plaid_api

    host = plaid.Environment.Sandbox
    if env == 'development':
        host = plaid.Environment.Development
    elif env == 'production':
        host = plaid.Environment.Production

    configuration = plaid.Configuration(host=host, api_key={'clientId': client_id, 'secret': secret})
    return plaid_api.PlaidApi(plaid.ApiClient(configuration))
