import os

import pytest
from coverage import Coverage

os.environ['APP_ENV'] = 'dev'

# Tests must not fetch secrets from GCP, including when a local .env enables it.
os.environ['USE_GCP_SECRETS'] = 'false'

# Fake creds so apps can import without a real .env (JSON persistence tests)
os.environ.setdefault('PLAID_CLIENT_ID', 'test-client-id')
os.environ.setdefault('PLAID_SECRET', 'test-secret')
os.environ.setdefault('PLAID_ENV', 'sandbox')


@pytest.fixture
def disable_coverage(cov: Coverage | None, monkeypatch: pytest.MonkeyPatch):
    if cov is not None:
        cov.stop()
        # Stopping parent coverage does not disable automatic child coverage.
        monkeypatch.delenv('COVERAGE_PROCESS_CONFIG', raising=False)
        monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
    try:
        yield
    finally:
        if cov is not None:
            cov.start()


@pytest.fixture
def records_dir(tmp_path, monkeypatch):
    """Isolate persistence under a fresh temp directory."""
    monkeypatch.setenv('RECORDS_DIR', str(tmp_path))
    return tmp_path
