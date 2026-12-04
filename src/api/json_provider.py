"""Flask JSON operations backed by orjson."""

from typing import Any

import orjson
from flask.json.provider import DefaultJSONProvider


class OrjsonProvider(DefaultJSONProvider):
    ensure_ascii = False
    sort_keys = False

    def dumps(self, obj: Any, **kwargs: Any) -> str:
        option = kwargs.pop('option', 0) | orjson.OPT_PASSTHROUGH_DATETIME
        if kwargs.pop('sort_keys', self.sort_keys):
            option |= orjson.OPT_SORT_KEYS
        if kwargs.pop('indent', None) is not None:
            option |= orjson.OPT_INDENT_2
        kwargs.pop('separators', None)
        return orjson.dumps(obj, default=kwargs.pop('default', self.default), option=option, **kwargs).decode('utf-8')

    def loads(self, s: str | bytes, **kwargs: Any) -> Any:
        return orjson.loads(s, **kwargs)
