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
