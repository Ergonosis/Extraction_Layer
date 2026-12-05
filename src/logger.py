import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import msgspec
import structlog
import structlog_gcp
from structlog.processors import JSONRenderer

_pyproject_path = Path(__file__).resolve().parent.parent / 'pyproject.toml'
assert _pyproject_path.is_file()
with _pyproject_path.open('rb') as f:
    pyproject_cfg = tomllib.load(f)


_processors = structlog_gcp.build_processors(
    service=pyproject_cfg['project']['name'], version=pyproject_cfg['project']['version']
)


def _serialize_json(obj: Any, *, default: Callable[[Any], Any] | None):
    return msgspec.json.encode(obj, enc_hook=default)


_processors = [JSONRenderer(serializer=_serialize_json) if isinstance(x, JSONRenderer) else x for x in _processors]
structlog.configure(processors=_processors, logger_factory=structlog.BytesLoggerFactory())

logger = structlog.stdlib.get_logger()


# structlog.contextvars.bind_contextvars(route='/api/v1/orders/{id}')
