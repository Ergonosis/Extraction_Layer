import os
from functools import cache
from pathlib import Path
from typing import Any, Literal, TypedDict, cast

from dotenv import load_dotenv as _load_dotenv

MISSING = sentinel('MISSING')


def env_bool(key: str, default: bool = False):
    raw = os.getenv(key)
    if raw is None:
        return default
    return raw.strip().lower() in {'1', 'true', 'yes', 'on'}


def env_int(key: str, default: int | MISSING = MISSING):
    raw = os.getenv(key)
    if raw is None:
        if default is not MISSING:
            return default
        raise ValueError(f'Expect env var {key} to be an int, but not set')
    return int(raw.strip())


def get_plaid_secret(plaid_env: str | None) -> str | None:
    secret_vars = {
        'sandbox': 'EXTRACTION_PORTAL_PLAID_SANDBOX_SECRET',
        'production': 'EXTRACTION_PORTAL_PLAID_PRODUCTION_SECRET',
    }
    env = (plaid_env or '').strip().lower()
    if env not in secret_vars:
        raise ValueError(
            f'Expect env var PLAID_ENV to be [sandbox] or [production], but {f"got {env}" if env else "not set"}'
        )
    return os.getenv(secret_vars[env])


def get_stripe_keys(stripe_env: str | None) -> tuple[str | None, str | None, str | None]:
    env = (stripe_env or '').strip().lower()
    if env not in {'sandbox', 'production'}:
        raise ValueError(
            f'Expect env var STRIPE_ENV to be [sandbox] or [production], but {f"got {env}" if env else "not set"}'
        )
    prefix = f'EXTRACTION_PORTAL_STRIPE_{env.upper()}'
    secret = os.getenv(f'{prefix}_SECRET')
    publishable = os.getenv(f'{prefix}_PUBLISHABLE_KEY')
    mode = 'test' if env == 'sandbox' else 'live'
    for name, value, allowed_prefixes in (
        (f'{prefix}_SECRET', secret, (f'sk_{mode}_', f'rk_{mode}_')),
        (f'{prefix}_PUBLISHABLE_KEY', publishable, (f'pk_{mode}_',)),
    ):
        if value and not value.startswith(allowed_prefixes):
            raise ValueError(f'{name} must be a Stripe {mode} key when STRIPE_ENV={env}')
    return secret, publishable, os.getenv(f'{prefix}_WEBHOOK_SECRET')


@cache
def _resolve_app_env() -> Literal['dev', 'staging', 'prod']:
    """Require APP_ENV to be explicitly set; intentionally no default fallback."""
    app_env = (os.getenv('APP_ENV') or '').strip().lower()
    ALLOWED_APP_ENV_VALUES = {'dev', 'staging', 'prod'}
    if app_env not in ALLOWED_APP_ENV_VALUES:
        raise ValueError(
            'Expect env var APP_ENV to be '
            + (' or ').join([f'[{x}]' for x in ALLOWED_APP_ENV_VALUES])
            + f' but {f"got {app_env}" if app_env else "not set"}'
        )
    return cast(Any, app_env)


@cache
def _resolve_flask_env() -> Literal['production', 'development']:
    flask_env = (os.getenv('FLASK_ENV') or '').strip().lower()
    ALLOWED_FLASK_ENV_VALUES = {'production', 'development'}
    if flask_env not in ALLOWED_FLASK_ENV_VALUES:
        raise ValueError(
            'Expect env var FLASK_ENV to be '
            + (' or ').join([f'[{x}]' for x in ALLOWED_FLASK_ENV_VALUES])
            + f' but {f"got {flask_env}" if flask_env else "not set"}'
        )
    return cast(Any, flask_env)


@cache
def load_env():
    root = Path(__file__).resolve().parent.parent
    _flask_env = _resolve_flask_env()
    app_env = _resolve_app_env()
    # Existing system values win; first file to define a value wins thereafter.
    for filename in ('.env.secret', f'.env.{app_env}', '.env'):
        _load_dotenv(root / filename, override=False)


load_env()


class EnvConfig(TypedDict):
    MAX_UPLOAD_BYTES: str
    GCP_PROJECT_ID: str
    GCP_REGION: str
    ENABLE_DEV_LOGIN: bool
    MIGRATION_ADVISORY_LOCK_ID: int
    ERG_UNIFICATION_JOB_NAME: str
    ERG_AUDITING_JOB_NAME: str
    GCS_BUCKET_NAME: str
    FLASK_ENV: Literal['production', 'development']
    APP_ENV: Literal['dev', 'staging', 'prod']
    SESSION_BACKEND: str


env_config = cast(EnvConfig, dict(os.environ))
env_config['FLASK_ENV'] = _resolve_flask_env()
env_config['APP_ENV'] = _resolve_app_env()

for key in EnvConfig.__required_keys__:
    assert env_config[key], f'Expect env var [{key}] to be set'

for key in ['ENABLE_DEV_LOGIN']:
    env_config[key] = env_bool(key, default=False)

for key in ['MIGRATION_ADVISORY_LOCK_ID']:
    env_config[key] = env_int(key)

for key in ['SESSION_BACKEND']:
    env_config[key] = cast(str, env_config[key]).strip().lower()

if env_config['ENABLE_DEV_LOGIN'] and env_config['FLASK_ENV'] == 'production':
    raise ValueError('ENABLE_DEV_LOGIN=true is forbidden in production')
