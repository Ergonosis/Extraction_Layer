from datetime import date, timedelta
from statistics import median
from timeit import repeat
from unittest.mock import Mock

from flask.json.provider import DefaultJSONProvider

from src.api.json_provider import MsgspecProvider


def test_msgspec_provider_is_faster_than_default_json_provider():
    rows = [{'name': str(i), 'age': i, 'date': date(2026, 1, 1) + timedelta(days=i)} for i in range(300)]
    app = Mock()
    default_provider = DefaultJSONProvider(app)
    msgspec_provider = MsgspecProvider(app)

    # Warm up both providers before measuring their default serialization.
    default_provider.dumps(rows)
    msgspec_provider.dumps(rows)
    iterations = 100
    default_time = median(repeat(lambda: default_provider.dumps(rows), number=iterations, repeat=5))
    msgspec_time = median(repeat(lambda: msgspec_provider.dumps(rows), number=iterations, repeat=5))

    print()
    print(f'DefaultJSONProvider: {default_time / iterations * 1e6:7.2f} µs/call')
    print(f'    MsgspecProvider: {msgspec_time / iterations * 1e6:7.2f} µs/call \t{default_time / msgspec_time:.2f}x')

    assert msgspec_time < default_time, f'msgspec={msgspec_time:.6f}s, default={default_time:.6f}s'
