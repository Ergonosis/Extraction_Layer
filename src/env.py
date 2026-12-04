import os
from functools import cache
from pathlib import Path
from typing import TypedDict, cast

from dotenv import load_dotenv as _load_dotenv


@cache
def load_env() -> None:
    root = Path(__file__).resolve().parent.parent
    variant = os.getenv('APP_ENV', '')
    if variant not in {'prod', 'dev'}:
        raise ValueError(
            f'Expect env var APP_ENV to be [prod] or [dev] but {f"got {variant}" if variant else "not set"}'
        )
    # Existing system values win; first file to define a value wins thereafter.
    for filename in ('.env.secret', f'.env.{variant}', '.env'):
        _load_dotenv(root / filename, override=False)


load_env()


class EnvConfig(TypedDict):
    MAX_UPLOAD_BYTES: str


env_config = cast(EnvConfig, os.environ)

assert env_config['MAX_UPLOAD_BYTES']
