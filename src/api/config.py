"""Settings loaded from environment variables, including Cloud Run secret injection."""

from __future__ import annotations

import os
from datetime import timedelta
from typing import ClassVar

from src.env import env_bool, env_config, get_plaid_secret, get_stripe_keys


def _env_list(value: str | None) -> list[str]:
    return [item.strip() for item in value.split(',') if item.strip()] if value else []


class Config:
    """Base configuration for the portal API."""

    SECRET_KEY = os.getenv('EXTRACTION_PORTAL_FLASK_SECRET_KEY')
    EXTRACTION_PORTAL_DATABASE_URL = os.getenv('EXTRACTION_PORTAL_DATABASE_URL')

    # Shared PostgreSQL state by default; Redis is an explicit fallback.
    REDIS_URL = os.getenv('REDIS_URL')
    RATELIMIT_STORAGE_BACKEND = os.environ['RATELIMIT_STORAGE_BACKEND'].strip().lower()
    DB_POOL_SIZE = int(os.environ['DB_POOL_SIZE'])
    DB_MAX_OVERFLOW = int(os.environ['DB_MAX_OVERFLOW'])

    # Microsoft Entra ID — multi-tenant SSO (issue #21)
    # Authority uses /organizations so any work/school tenant can sign in.
    EXTRACTION_PORTAL_MSGRAPH_CLIENT_ID = os.getenv('EXTRACTION_PORTAL_MSGRAPH_CLIENT_ID')
    EXTRACTION_PORTAL_MSGRAPH_CLIENT_SECRET = os.getenv('EXTRACTION_PORTAL_MSGRAPH_CLIENT_SECRET')
    # Optional / legacy: single-tenant Graph app scripts may still read this.
    # Portal SSO does NOT use EXTRACTION_PORTAL_MSGRAPH_TENANT_ID as the login boundary — authority is
    # /organizations below, with optional MS_TENANT_ALLOWLIST.
    EXTRACTION_PORTAL_MSGRAPH_TENANT_ID = os.getenv('EXTRACTION_PORTAL_MSGRAPH_TENANT_ID')
    MS_AUTHORITY = os.environ['MS_AUTHORITY']
    # Callback paths are combined dynamically with the incoming request origin (validated against CORS_ORIGINS).
    MS_REDIRECT_API_PATH = os.environ['MS_REDIRECT_API_PATH']
    # Separate redirect for Graph delegated consent (issue #25) — register in Entra.
    MS_GRAPH_REDIRECT_API_PATH = os.environ['MS_GRAPH_REDIRECT_API_PATH']
    # Comma-separated Entra tenant IDs; empty = allow any organizational tenant
    MS_TENANT_ALLOWLIST: ClassVar[list[str]] = _env_list(os.getenv('MS_TENANT_ALLOWLIST'))
    # Do not pass openid/profile/offline_access — MSAL adds reserved OIDC scopes itself.
    MS_SSO_SCOPES: ClassVar[list[str]] = ['email']

    # Where the browser returns after successful SSO
    PORTAL_POST_LOGIN_PATH = os.environ['PORTAL_POST_LOGIN_PATH']

    # Stripe Billing — off by default (mock adapter). Set STRIPE_ENABLED=true + keys to go live/test.
    STRIPE_ENABLED = env_bool('STRIPE_ENABLED', False)
    STRIPE_ENV = (os.getenv('STRIPE_ENV') or '').strip().lower()
    STRIPE_SECRET_KEY, STRIPE_PUBLISHABLE_KEY, STRIPE_WEBHOOK_SECRET = get_stripe_keys(STRIPE_ENV)
    BILLING_JOB_SECRET = os.getenv('BILLING_JOB_SECRET')
    BILLING_PAST_DUE_GRACE_DAYS = int(os.environ['BILLING_PAST_DUE_GRACE_DAYS'])
    EXTRACTION_PORTAL_BILLING_SMTP_PASSWORD = os.getenv(
        'EXTRACTION_PORTAL_BILLING_SMTP_PASSWORD', ''
    )  # in GCP Secret Manager

    # Plaid (used by later issues)
    EXTRACTION_PORTAL_PLAID_CLIENT_ID = os.getenv('EXTRACTION_PORTAL_PLAID_CLIENT_ID')
    PLAID_ENV = (os.getenv('PLAID_ENV') or '').strip().lower()
    PLAID_SECRET = get_plaid_secret(PLAID_ENV)
    # Where portal-triggered Plaid exports write JSON (issue #27)
    PLAID_RECORDS_DIR = os.environ['PLAID_RECORDS_DIR']

    # CRM: the first customer's Wealthbox token is bound to one organization.
    EXTRACTION_PORTAL_WEALTHBOX_ACCESS_TOKEN = os.getenv('EXTRACTION_PORTAL_WEALTHBOX_ACCESS_TOKEN')
    EXTRACTION_PORTAL_WEALTHBOX_ORGANIZATION_ID = os.getenv('EXTRACTION_PORTAL_WEALTHBOX_ORGANIZATION_ID')

    # Fernet key for token encryption (used by later issues)
    EXTRACTION_PORTAL_FERNET_KEY = os.getenv('EXTRACTION_PORTAL_FERNET_KEY')
    # Optional previous Fernet keys (comma-separated) for decrypt during rotation.
    EXTRACTION_PORTAL_FERNET_PREVIOUS_KEYS: ClassVar[list[str]] = _env_list(
        os.getenv('EXTRACTION_PORTAL_FERNET_PREVIOUS_KEYS')
    )
    # CORS: allowed portal origins
    CORS_ORIGINS: ClassVar[list[str]] = [origin.rstrip('/') for origin in _env_list(os.environ['CORS_ORIGINS'])]

    # Production Cloud Run image: directory of `portal/dist` for same-origin SPA.
    # Empty / missing = API-only (local `flask run` + Vite on :5175).
    PORTAL_STATIC_DIR = os.getenv('PORTAL_STATIC_DIR')

    # Content-Security-Policy for SPA responses (issue #33).
    # Values: off | report-only | enforce. Empty = enforce in production, report-only otherwise.
    CSP_MODE = os.getenv('CSP_MODE')
    CSP_POLICY = os.getenv('CSP_POLICY')

    SQLALCHEMY_DATABASE_URI = EXTRACTION_PORTAL_DATABASE_URL
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS: ClassVar[dict] = {
        'pool_pre_ping': True,
        'pool_size': DB_POOL_SIZE,
        'max_overflow': DB_MAX_OVERFLOW,
    }

    # Session cookie hardening
    # Firebase Hosting only forwards this cookie name to Cloud Run.
    SESSION_COOKIE_NAME = '__session'
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    # Secure cookies break plain http://localhost; enable in production (or set env).
    SESSION_COOKIE_SECURE = env_bool('SESSION_COOKIE_SECURE', default=(env_config['FLASK_ENV'] == 'production'))
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    SESSION_REFRESH_EACH_REQUEST = True

    # Shared sessions; schema creation is handled by the migration Job.
    SESSION_TYPE = 'redis' if env_config['SESSION_BACKEND'] == 'redis' else 'sqlalchemy'
    SESSION_SQLALCHEMY_TABLE = 'sessions'
    SESSION_PERMANENT = True
    SESSION_USE_SIGNER = bool(SECRET_KEY)
    SESSION_KEY_PREFIX = 'portal:session:'
