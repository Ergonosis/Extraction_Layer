from typing import Any

import msgspec
from flask.json.provider import DefaultJSONProvider


class MsgspecProvider(DefaultJSONProvider):
    ensure_ascii = False
    sort_keys = False

    def dumps(self, obj: Any, **kwargs: Any) -> str:
        default = kwargs.pop('default', self.default)

        order = 'sorted' if kwargs.pop('sort_keys', self.sort_keys) else None
        indent = kwargs.pop('indent', None)
        kwargs.pop('separators', None)
        encoded = msgspec.json.encode(obj, enc_hook=default, order=order, **kwargs)

        if indent is not None:
            encoded = msgspec.json.format(encoded, indent=2)
        return encoded.decode('utf-8')

    def loads(self, s: str | bytes, **kwargs: Any) -> Any:
        return msgspec.json.decode(s, **kwargs)
