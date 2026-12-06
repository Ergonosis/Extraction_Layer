import os
from functools import cache
from pathlib import Path
from typing import Literal, TypedDict, cast

from dotenv import load_dotenv as _load_dotenv


def env_bool(key: str, default: bool = False):
    raw = os.getenv(key)
    if raw is None:
        return default
    return raw.strip().lower() in {'1', 'true', 'yes', 'on'}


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
def load_env() -> None:
    root = Path(__file__).resolve().parent.parent
    flask_env = os.getenv('FLASK_ENV')
    if flask_env not in {'production', 'development'}:
        raise ValueError(
            f'Expect env var FLASK_ENV to be [production] or [development] but '
            f'{f"got {flask_env}" if flask_env else "not set"}'
        )
    variant = 'prod' if flask_env == 'production' else 'dev'
    # Existing system values win; first file to define a value wins thereafter.
    for filename in ('.env.secret', f'.env.{variant}', '.env'):
        _load_dotenv(root / filename, override=False)
    # Local testing: repo-root `.env` is always authoritative.
    if flask_env == 'development':
        _load_dotenv(root / '.env', override=True)


load_env()


class EnvConfig(TypedDict):
    MAX_UPLOAD_BYTES: str
    GCP_PROJECT_ID: str
    GCP_REGION: str
    ENABLE_DEV_LOGIN: bool
    ERG_FULL_PIPELINE_WORKFLOW_NAME: str
    FLASK_ENV: Literal['production', 'development']
    SESSION_BACKEND: str


env_config = cast(EnvConfig, dict(os.environ))

for key in EnvConfig.__required_keys__:
    assert env_config[key], f'Expect env var [{key}] to be set'

for key in ['ENABLE_DEV_LOGIN']:
    env_config[key] = env_bool(key)
for key in ['FLASK_ENV', 'SESSION_BACKEND']:
    env_config[key] = os.getenv(key, '').strip().lower()

if env_config['ENABLE_DEV_LOGIN'] and env_config['FLASK_ENV'] == 'production':
    raise ValueError('ENABLE_DEV_LOGIN is not supported in production')
