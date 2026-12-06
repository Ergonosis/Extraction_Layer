"""Commercial access gate: plan + payment method, free account, admin bypass."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.billing.entitlement import EntitlementError, assert_commercial_access


def _billing(**kwargs):
    defaults = {
        'entitlement': 'enabled',
        'free_account': False,
        'flat_enabled': False,
        'exports_enabled': False,
        'api_calls_enabled': False,
        'default_payment_method_id': None,
        'pm_last4': None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _patch_row(monkeypatch: pytest.MonkeyPatch, row):
    result = MagicMock()
    result.scalars.return_value.one_or_none.return_value = row
    monkeypatch.setattr('src.billing.entitlement.db.session.execute', MagicMock(return_value=result))


def test_missing_billing_row_blocks(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, None)
    with pytest.raises(EntitlementError) as exc:
        assert_commercial_access(1)
    assert exc.value.reason == 'missing_plan_and_payment_method'
    assert 'Payment plan and payment method' in exc.value.user_message


def test_plan_only_blocks(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, _billing(flat_enabled=True))
    with pytest.raises(EntitlementError) as exc:
        assert_commercial_access(1)
    assert exc.value.reason == 'missing_payment_method'


def test_pm_only_blocks(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, _billing(pm_last4='4242'))
    with pytest.raises(EntitlementError) as exc:
        assert_commercial_access(1)
    assert exc.value.reason == 'missing_plan'


def test_plan_and_pm_allows(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, _billing(exports_enabled=True, default_payment_method_id='pm_123'))
    assert_commercial_access(1)


def test_free_account_allows_without_plan_or_pm(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, _billing(free_account=True))
    assert_commercial_access(1)


def test_suspended_blocks_even_when_free(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, _billing(free_account=True, entitlement='suspended'))
    with pytest.raises(EntitlementError) as exc:
        assert_commercial_access(1)
    assert exc.value.reason == 'suspended'


def test_platform_admin_bypasses(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, None)
    monkeypatch.setattr('src.billing.entitlement.user_is_platform_admin', lambda user: True)
    assert_commercial_access(1, user=SimpleNamespace(email='admin@example.com', ms_oid=None))


def test_invalid_organization_rejected():
    with pytest.raises(EntitlementError) as exc:
        assert_commercial_access(0)
    assert exc.value.reason == 'invalid_organization'
