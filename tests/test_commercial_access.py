"""Commercial access gate: Active billing + plan + payment method; free account."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.api.extensions import db
from src.billing.entitlement import EntitlementError, assert_commercial_access
from src.billing.models import OrganizationBilling
from tests.organization_helpers import CSRF, invite


def _billing(**kwargs):
    defaults = {
        'status': 'active',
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
    assert exc.value.reason == 'setup_required'
    assert 'Complete billing setup' in exc.value.user_message


def test_setup_required_blocks_even_with_plan_and_pm(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, _billing(status='setup_required', flat_enabled=True, default_payment_method_id='pm_123'))
    with pytest.raises(EntitlementError) as exc:
        assert_commercial_access(1)
    assert exc.value.reason == 'setup_required'


def test_canceled_blocks(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, _billing(status='canceled', flat_enabled=True, pm_last4='4242'))
    with pytest.raises(EntitlementError) as exc:
        assert_commercial_access(1)
    assert exc.value.reason == 'billing_inactive'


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


def test_plan_and_pm_allows_when_active(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, _billing(exports_enabled=True, default_payment_method_id='pm_123'))
    assert_commercial_access(1)


def test_past_due_allows_during_grace(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, _billing(status='past_due', exports_enabled=True, default_payment_method_id='pm_123'))
    assert_commercial_access(1)


def test_free_account_allows_without_plan_or_pm(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, _billing(status='setup_required', free_account=True))
    assert_commercial_access(1)


def test_suspended_blocks_even_when_free(monkeypatch: pytest.MonkeyPatch):
    _patch_row(monkeypatch, _billing(free_account=True, entitlement='suspended'))
    with pytest.raises(EntitlementError) as exc:
        assert_commercial_access(1)
    assert exc.value.reason == 'suspended'


def test_platform_admin_does_not_bypass(monkeypatch: pytest.MonkeyPatch):
    """User object is ignored for the gate; setup_required still blocks."""
    _patch_row(monkeypatch, _billing(status='setup_required'))
    with pytest.raises(EntitlementError) as exc:
        assert_commercial_access(1, user=SimpleNamespace(email='admin@example.com', ms_oid=None))
    assert exc.value.reason == 'setup_required'


def test_invalid_organization_rejected():
    with pytest.raises(EntitlementError) as exc:
        assert_commercial_access(0)
    assert exc.value.reason == 'invalid_organization'


def test_billing_gates_extractions_but_not_invitations(portal):
    admin = portal.client_for(2)
    assert invite(admin).status_code == 201
    save = admin.put('/api/crm/wealthbox/credentials', json={'access_token': 'abc'}, headers=CSRF)
    assert save.status_code == 403
    for url in ('/api/plaid/export', '/api/msgraph/export', '/api/crm/pull', '/api/upload'):
        assert admin.post(url, json={}, headers=CSRF).status_code == 403, url

    db.session.add(OrganizationBilling(organization_id=1, free_account=True, status='active'))
    db.session.commit()
    assert admin.post('/api/crm/pull', json={}, headers=CSRF).get_json()['error'] == 'CRM_NOT_CONFIGURED'
