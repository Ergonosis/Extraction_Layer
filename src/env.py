from pathlib import Path
from typing import TypedDict, cast

from dotenv import dotenv_values

_env_config = dotenv_values(Path(__file__).parent.parent / '.env.dev')


class EnvConfig(TypedDict):
    MAX_UPLOAD_BYTES: str


env_config = cast(EnvConfig, _env_config)

assert env_config['MAX_UPLOAD_BYTES']
