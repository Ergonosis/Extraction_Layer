"""Settings loaded from environment variables / GCP Secret Manager."""

from __future__ import annotations

import os
from datetime import timedelta
from typing import ClassVar

from src.env import load_env

load_env()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {'1', 'true', 'yes', 'on'}


def _secret_from_gcp(secret_id: str) -> str | None:
    """Load the latest secret value from GCP Secret Manager, or None on failure/skip."""
    project = os.getenv('GCP_PROJECT_ID', '')
    if not project or not secret_id:
        return None
    try:
        from google.cloud import secretmanager

        client = secretmanager.SecretManagerServiceClient()
        name = f'projects/{project}/secrets/{secret_id}/versions/latest'
        response = client.access_secret_version(request={'name': name})
        return response.payload.data.decode('utf-8')
    except Exception:
        return None


def _load_secret(env_name: str, default: str = '') -> str:
    """Prefer GCP Secret Manager when USE_GCP_SECRETS is set; else env / default."""
    if _env_bool('USE_GCP_SECRETS', False):
        value = _secret_from_gcp(env_name)
        if value:
            return value
    return os.getenv(env_name, default)


class Config:
    """Base configuration for the portal API."""

    FLASK_ENV = os.getenv('FLASK_ENV', 'development')
    GCP_PROJECT_ID = os.getenv('GCP_PROJECT_ID', '')
    GCP_REGION = os.getenv('GCP_REGION', '')
    ERG_FULL_PIPELINE_WORKFLOW_NAME = os.getenv('ERG_FULL_PIPELINE_WORKFLOW_NAME', '')

    SECRET_KEY = _load_secret('EXTRACTION_PORTAL_FLASK_SECRET_KEY', 'dev-only-change-me')
    # Local default: dedicated extraction-portal-postgres Docker container (host port 5434).
    # Do not use 5432/5433 (other projects). Override with EXTRACTION_PORTAL_DATABASE_URL for Cloud SQL in production.
    EXTRACTION_PORTAL_DATABASE_URL = os.getenv(
        'EXTRACTION_PORTAL_DATABASE_URL', 'postgresql://portal:portal@localhost:5434/portal'
    )

    # Shared PostgreSQL state by default; Redis is an explicit fallback.
    REDIS_URL = os.getenv('REDIS_URL', '')
    SESSION_BACKEND = os.getenv('SESSION_BACKEND', 'sqlalchemy').strip().lower()
    RATELIMIT_STORAGE_BACKEND = os.getenv('RATELIMIT_STORAGE_BACKEND', 'sqlalchemy').strip().lower()
    DB_POOL_SIZE = int(os.getenv('DB_POOL_SIZE', '5'))
    DB_MAX_OVERFLOW = int(os.getenv('DB_MAX_OVERFLOW', '5'))

    # Microsoft Entra ID — multi-tenant SSO (issue #21)
    # Authority uses /organizations so any work/school tenant can sign in.
    MSGRAPH_CLIENT_ID = os.getenv('MSGRAPH_CLIENT_ID', '')
    MSGRAPH_CLIENT_SECRET = _load_secret('MSGRAPH_CLIENT_SECRET', '')
    # Optional / legacy: single-tenant Graph app scripts may still read this.
    # Portal SSO does NOT use MSGRAPH_TENANT_ID as the login boundary — authority is
    # /organizations below, with optional MS_TENANT_ALLOWLIST.
    MSGRAPH_TENANT_ID = os.getenv('MSGRAPH_TENANT_ID', '')
    MS_AUTHORITY = os.getenv('MS_AUTHORITY', 'https://login.microsoftonline.com/organizations')
    # Local default goes through the Vite proxy so the session cookie is set on the SPA origin.
    MS_REDIRECT_URI = os.getenv('MS_REDIRECT_URI', 'http://localhost:5175/api/auth/callback')
    # Separate redirect for Graph delegated consent (issue #25) — register in Entra.
    MS_GRAPH_REDIRECT_URI = os.getenv('MS_GRAPH_REDIRECT_URI', 'http://localhost:5175/api/msgraph/callback')
    # Comma-separated Entra tenant IDs; empty = allow any organizational tenant
    MS_TENANT_ALLOWLIST: ClassVar[list[str]] = [
        tid.strip() for tid in os.getenv('MS_TENANT_ALLOWLIST', '').split(',') if tid.strip()
    ]
    # Do not pass openid/profile/offline_access — MSAL adds reserved OIDC scopes itself.
    MS_SSO_SCOPES: ClassVar[list[str]] = ['email']

    # Where the browser returns after successful SSO
    PORTAL_URL = os.getenv('PORTAL_URL', 'http://localhost:5175').rstrip('/')
    PORTAL_POST_LOGIN_PATH = os.getenv('PORTAL_POST_LOGIN_PATH', '/connections')

    # LOCAL ONLY: POST /api/auth/dev-login. Never enable in production.
    # Requires FLASK_ENV != production AND ENABLE_DEV_LOGIN=true.
    ENABLE_DEV_LOGIN = _env_bool('ENABLE_DEV_LOGIN', False)

    # Stripe Billing — off by default (mock adapter). Set STRIPE_ENABLED=true + keys to go live/test.
    STRIPE_ENABLED = _env_bool('STRIPE_ENABLED', False)
    STRIPE_SECRET_KEY = _load_secret('STRIPE_SECRET_KEY', '')
    STRIPE_PUBLISHABLE_KEY = os.getenv('STRIPE_PUBLISHABLE_KEY', '')
    STRIPE_WEBHOOK_SECRET = _load_secret('STRIPE_WEBHOOK_SECRET', '')
    BILLING_JOB_SECRET = os.getenv('BILLING_JOB_SECRET', '')
    BILLING_PAST_DUE_GRACE_DAYS = int(os.getenv('BILLING_PAST_DUE_GRACE_DAYS', '5') or '5')

    # Plaid (used by later issues)
    PLAID_CLIENT_ID = os.getenv('PLAID_CLIENT_ID', '')
    PLAID_SECRET = _load_secret('PLAID_SECRET', '')
    PLAID_ENV = os.getenv('PLAID_ENV', 'sandbox')
    # Where portal-triggered Plaid exports write JSON (issue #27)
    PLAID_RECORDS_DIR = os.getenv('PLAID_RECORDS_DIR', 'records')

    # Fernet key for token encryption (used by later issues)
    EXTRACTION_PORTAL_FERNET_KEY = _load_secret('EXTRACTION_PORTAL_FERNET_KEY', '')
    # Optional previous Fernet keys (comma-separated) for decrypt during rotation.
    EXTRACTION_PORTAL_FERNET_PREVIOUS_KEYS: ClassVar[list[str]] = [
        k.strip() for k in os.getenv('EXTRACTION_PORTAL_FERNET_PREVIOUS_KEYS', '').split(',') if k.strip()
    ]
    # When true (or FLASK_ENV=production), prefer Secret Manager for secrets.
    USE_GCP_SECRETS = _env_bool('USE_GCP_SECRETS', False)

    # CORS: portal origin for local Vite dev server
    CORS_ORIGINS: ClassVar[list[str]] = [
        origin.strip() for origin in os.getenv('CORS_ORIGINS', 'http://localhost:5175').split(',') if origin.strip()
    ]

    # Production Cloud Run image: directory of `portal/dist` for same-origin SPA.
    # Empty / missing = API-only (local `flask run` + Vite on :5175).
    PORTAL_STATIC_DIR = os.getenv('PORTAL_STATIC_DIR', '')

    # Content-Security-Policy for SPA responses (issue #33).
    # Values: off | report-only | enforce. Empty = enforce in production, report-only otherwise.
    CSP_MODE = os.getenv('CSP_MODE', '')
    CSP_POLICY = os.getenv('CSP_POLICY', '')

    SQLALCHEMY_DATABASE_URI = EXTRACTION_PORTAL_DATABASE_URL
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS: ClassVar[dict] = {
        'pool_pre_ping': True,
        'pool_size': DB_POOL_SIZE,
        'max_overflow': DB_MAX_OVERFLOW,
    }

    # Session cookie hardening
    # Firebase Hosting only forwards this cookie name to Cloud Run.
    SESSION_COOKIE_NAME = os.getenv('SESSION_COOKIE_NAME', '__session' if FLASK_ENV == 'production' else 'session')
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    # Secure cookies break plain http://localhost; enable in production (or set env).
    SESSION_COOKIE_SECURE = _env_bool('SESSION_COOKIE_SECURE', default=(FLASK_ENV == 'production'))
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    SESSION_REFRESH_EACH_REQUEST = True

    # Shared sessions; schema creation is handled by the migration Job.
    SESSION_TYPE = 'redis' if SESSION_BACKEND == 'redis' else 'sqlalchemy'
    SESSION_SQLALCHEMY_TABLE = 'sessions'
    SESSION_PERMANENT = True
    SESSION_USE_SIGNER = True
    SESSION_KEY_PREFIX = 'portal:session:'
