"""Tests for platform admin allowlist matching and customer billing access."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from src.billing.admins import bootstrap_admin_emails, bootstrap_admin_oids, is_platform_admin
from tests.crm_helpers import CSRF, make_admin


def test_bootstrap_admin_emails_parses_csv(monkeypatch):
    monkeypatch.setenv('PLATFORM_ADMIN_EMAILS', 'Alice@Ergonosis.com, bob@ergonosis.com')
    assert bootstrap_admin_emails() == {'alice@ergonosis.com', 'bob@ergonosis.com'}


def test_bootstrap_admin_oids_parses_csv(monkeypatch):
    monkeypatch.setenv('PLATFORM_ADMIN_MS_OIDS', 'AAA-BBB, ccc-ddd')
    assert bootstrap_admin_oids() == {'aaa-bbb', 'ccc-ddd'}


def test_is_platform_admin_via_env_email(monkeypatch):
    monkeypatch.setenv('PLATFORM_ADMIN_EMAILS', 'dante@ergonosis.com')
    monkeypatch.delenv('PLATFORM_ADMIN_MS_OIDS', raising=False)
    with patch('src.billing.admins.db') as mock_db:
        mock_db.session.execute.return_value.scalars.return_value.all.return_value = []
        assert is_platform_admin(email='Dante@Ergonosis.com') is True
        assert is_platform_admin(email='other@ergonosis.com') is False


def test_is_platform_admin_via_env_oid(monkeypatch):
    monkeypatch.delenv('PLATFORM_ADMIN_EMAILS', raising=False)
    monkeypatch.setenv('PLATFORM_ADMIN_MS_OIDS', '1111-2222')
    with patch('src.billing.admins.db') as mock_db:
        mock_db.session.execute.return_value.scalars.return_value.all.return_value = []
        assert is_platform_admin(ms_oid='1111-2222') is True
        assert is_platform_admin(ms_oid='9999') is False


def test_is_platform_admin_via_table_row(monkeypatch):
    monkeypatch.delenv('PLATFORM_ADMIN_EMAILS', raising=False)
    monkeypatch.delenv('PLATFORM_ADMIN_MS_OIDS', raising=False)
    row = MagicMock()
    row.ms_oid = 'abcd-efgh'
    row.email = 'staff@ergonosis.com'
    with patch('src.billing.admins.db') as mock_db:
        mock_db.session.execute.return_value.scalars.return_value.all.return_value = [row]
        assert is_platform_admin(ms_oid='ABCD-EFGH') is True
        assert is_platform_admin(email='STAFF@ergonosis.com') is True
        assert is_platform_admin(email='nope@ergonosis.com') is False


@pytest.mark.parametrize(
    ('method', 'path'),
    [
        ('get', '/api/billing/summary'),
        ('get', '/api/billing/usage'),
        ('get', '/api/billing/invoices'),
        ('post', '/api/billing/setup-session'),
        ('post', '/api/billing/portal-session'),
    ],
)
def test_customer_billing_requires_administrator(crm, monkeypatch, method, path):
    from src.billing import services

    monkeypatch.setattr(services, 'customer_summary', lambda org: {'organization_id': org})
    monkeypatch.setattr(services, 'usage_totals', lambda org: {})
    monkeypatch.setattr(services, 'list_invoices', lambda org: [])
    monkeypatch.setattr(services, 'create_setup_session', lambda org, **kw: {'organization_id': org})
    monkeypatch.setattr(services, 'create_portal_session', lambda org: {'organization_id': org})

    def call():
        return getattr(crm.client, method)(path, headers=CSRF)

    assert call().status_code == 403
    make_admin()
    assert call().status_code == 200
    crm.sign_in(2)
    assert call().status_code == 403
    monkeypatch.setenv('PLATFORM_ADMIN_EMAILS', 'user2@example.com')
    assert call().status_code == 200
