import os

import pytest
from coverage import Coverage

os.environ['FLASK_ENV'] = 'development'
os.environ.setdefault('APP_ENV', 'dev')

# Fake creds so apps can import without a real .env (JSON persistence tests)
os.environ.setdefault('EXTRACTION_PORTAL_PLAID_CLIENT_ID', 'test-client-id')
os.environ.setdefault('EXTRACTION_PORTAL_PLAID_SANDBOX_SECRET', 'test-secret')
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
def crm(monkeypatch):
    """Portal app with organizations and fake CRM providers."""
    from tests.crm_helpers import crm_app

    with crm_app(monkeypatch) as context:
        yield context


@pytest.fixture
def portal(monkeypatch):
    """Portal app with organizations, members, and mocked Microsoft sign-in."""
    from tests.organization_helpers import portal_app

    with portal_app(monkeypatch) as context:
        yield context


@pytest.fixture
def records_dir(tmp_path, monkeypatch):
    """Isolate persistence under a fresh temp directory."""
    monkeypatch.setenv('RECORDS_DIR', str(tmp_path))
    return tmp_path
