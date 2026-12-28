"""Per-organization CRM credentials and administrator permissions."""

import logging
from datetime import UTC, datetime

import pytest

from src.api.crm.credentials import DatabaseCrmCredentialProvider
from src.api.crm.models import CrmAccount, CrmError
from src.api.crypto import decrypt_token
from src.api.extensions import db
from src.api.models import CrmContactExtract, CrmCredential, CrmPullRun, CrmSettings, User
from tests.test_crm import CSRF, FakeClient, FakeProvider, _pull, _response, _wealthbox, crm  # noqa: F401


def _admin(org=1):
    user = db.session.get(User, org)
    user.is_org_admin = True
    db.session.commit()


def _save(crm, token, url='/api/crm/wealthbox/credentials', **extra):  # noqa: F811
    return crm.client.put(url, json={'access_token': token, **extra}, headers=CSRF)


def _token(org):
    db.session.expire_all()
    return DatabaseCrmCredentialProvider(db.session).get_credentials(org, 'wealthbox')


def test_organizations_save_and_pull_with_separate_encrypted_tokens(crm, caplog):  # noqa: F811
    caplog.set_level(logging.INFO)
    clients = {'org-two-secret': FakeClient(), 'org-three-secret': FakeClient()}
    clients['org-two-secret'].account = CrmAccount('20', 'Second firm')
    clients['org-three-secret'].account = CrmAccount('30', 'Third firm')
    used = []

    def build(token):
        used.append(token)
        return clients[token]

    crm.factory.register(FakeProvider('wealthbox', 'Wealthbox', build))
    for org, token in ((2, 'org-two-secret'), (3, 'org-three-secret')):
        _admin(org)
        crm.sign_in(org)
        response = _save(crm, token, organization_id=1)
        assert response.status_code == 200
        assert token not in response.get_data(as_text=True)
        assert _pull(crm).status_code == 200
        assert _token(org) == token
        settings = CrmSettings.query.filter_by(organization_id=org, provider='wealthbox').one()
        credential = db.session.get(CrmCredential, settings.id)
        assert token.encode() not in bytes(credential.access_token_enc)
        assert decrypt_token(bytes(credential.access_token_enc)) == token
        assert credential.updated_by_user_id == org
        assert settings.credential_ref is None
        for url in ('/api/crm/status', '/api/crm/setup', '/api/crm/pulls'):
            text = crm.client.get(url).get_data(as_text=True)
            assert token not in text
            assert bytes(credential.access_token_enc).decode() not in text
        assert token not in caplog.text

    assert used == ['org-two-secret', 'org-two-secret', 'org-three-secret', 'org-three-secret']
    assert _token(1) == 'test-wealthbox-token'
    assert CrmSettings.query.filter_by(organization_id=3).one().external_account_name == 'Third firm'


def test_replace_and_remove_preserve_contacts_and_history(crm):  # noqa: F811
    _admin()
    assert _pull(crm).status_code == 200
    crm.fake.error = CrmError('CRM_CREDENTIALS_REJECTED', 'Wealthbox rejected the access token.', 502)
    assert _pull(crm).status_code == 502
    crm.fake.error = None

    assert _save(crm, 'replacement-token').status_code == 200
    assert _token(1) == 'replacement-token'
    settings = CrmSettings.query.filter_by(organization_id=1).one()
    assert settings.status == 'connected'
    assert settings.last_pull_error is None

    response = crm.client.delete('/api/crm/wealthbox/credentials', headers=CSRF)
    assert response.status_code == 200
    assert _token(1) is None
    assert CrmContactExtract.query.filter_by(organization_id=1).count() == 1
    assert CrmPullRun.query.filter_by(organization_id=1).count() == 2
    assert crm.client.get('/api/crm/status').get_json()[0]['credentials_configured'] is False
    assert _pull(crm).status_code == 503


@pytest.mark.parametrize('token', [None, '', '   ', 123, ['token'], 'has space', 'bad\ninside', 'x' * 4097, 'é'])
def test_invalid_token_input_is_rejected(crm, token):  # noqa: F811
    _admin()
    assert _save(crm, token).status_code == 400
    assert crm.fake.calls == 0
    assert _token(1) == 'test-wealthbox-token'


def test_rejected_and_mismatched_tokens_keep_existing_token(crm):  # noqa: F811
    _admin()
    assert _save(crm, 'initial').status_code == 200
    crm.fake.error = CrmError('CRM_CREDENTIALS_REJECTED', 'Wealthbox rejected the access token.', 502)
    response = _save(crm, 'rejected-token')
    assert response.status_code == 502
    assert 'rejected-token' not in response.get_data(as_text=True)
    assert _token(1) == 'initial'

    crm.fake.error = None
    crm.fake.account = CrmAccount('99', 'Different account')
    assert _save(crm, 'different-account').status_code == 409
    assert _token(1) == 'initial'
    assert _save(crm, 'token', url='/api/crm/unknown/credentials').status_code == 400

    _admin(3)
    crm.sign_in(3)
    crm.fake.error = CrmError('CRM_CREDENTIALS_REJECTED', 'Wealthbox rejected the access token.', 502)
    assert _save(crm, 'rejected-token').status_code == 502
    assert CrmSettings.query.filter_by(organization_id=3).count() == 0


def test_changes_blocked_during_pull_and_disabled_state_preserved(crm, monkeypatch):  # noqa: F811
    _admin()
    settings = CrmSettings.query.filter_by(organization_id=1).one()
    run = CrmPullRun(
        organization_id=1,
        crm_settings_id=settings.id,
        provider='wealthbox',
        triggered_by_user_id=1,
        status='running',
        started_at=datetime.now(UTC),
    )
    db.session.add(run)
    db.session.commit()
    assert _save(crm, 'new-token').status_code == 409
    assert crm.client.delete('/api/crm/wealthbox/credentials', headers=CSRF).status_code == 409
    assert _token(1) == 'test-wealthbox-token'

    run.status = 'succeeded'
    db.session.commit()

    def start_pull_during_verification():
        run.status = 'running'
        db.session.commit()
        return crm.fake.account

    monkeypatch.setattr(crm.fake, 'fetch_account', start_pull_during_verification)
    assert _save(crm, 'new-token').status_code == 409
    assert _token(1) == 'test-wealthbox-token'

    run.status = 'succeeded'
    settings.status = 'disabled'
    db.session.commit()
    monkeypatch.setattr(crm.fake, 'fetch_account', lambda: crm.fake.account)
    assert _save(crm, 'new-token').status_code == 200
    db.session.refresh(settings)
    assert settings.status == 'disabled'


def test_decryption_failure_records_safe_failed_pull(crm):  # noqa: F811
    assert _pull(crm).status_code == 200
    credential = CrmCredential.query.one()
    credential.access_token_enc = b'unreadable'
    db.session.commit()
    assert crm.client.get('/api/crm/status').status_code == 200
    response = _pull(crm)
    assert response.status_code == 503
    run = CrmPullRun.query.order_by(CrmPullRun.id.desc()).first()
    assert run.status == 'failed'
    assert run.error_code == 'CRM_CREDENTIALS_UNREADABLE'
    assert CrmContactExtract.query.filter_by(organization_id=1).count() == 1


def test_regular_users_and_organization_admins_are_restricted(crm):  # noqa: F811
    assert crm.client.get('/api/crm/permissions').get_json() == {'can_manage': False}
    assert crm.client.get('/api/auth/me').get_json()['is_org_admin'] is False
    assert crm.client.get('/api/crm/setup').status_code == 403
    assert _save(crm, 'new-token').status_code == 403
    assert crm.client.delete('/api/crm/wealthbox/credentials', headers=CSRF).status_code == 403

    _admin()
    assert crm.client.get('/api/crm/permissions').get_json() == {'can_manage': True}
    assert crm.client.get('/api/auth/me').get_json()['is_org_admin'] is True
    assert crm.client.get('/api/crm/setup').status_code == 200
    assert crm.client.get('/api/admin/crm/orgs').status_code == 403
    assert crm.client.get('/api/admin/crm/orgs/2').status_code == 403
    assert crm.client.get('/api/admin/crm/orgs/2/users').status_code == 403
    assert _save(crm, 'new-token', url='/api/admin/crm/orgs/2/wealthbox/credentials').status_code == 403
    assert crm.client.delete('/api/admin/crm/orgs/2/wealthbox/credentials', headers=CSRF).status_code == 403
    response = crm.client.put('/api/admin/crm/orgs/1/users/1/admin', json={'is_org_admin': True}, headers=CSRF)
    assert response.status_code == 403

    assert crm.client.put('/api/crm/wealthbox/credentials', json={'access_token': 'new-token'}).status_code == 403
    assert crm.client.delete('/api/crm/wealthbox/credentials').status_code == 403
    assert _token(1) == 'test-wealthbox-token'

    anonymous = crm.app.test_client()
    assert anonymous.get('/api/crm/setup').status_code == 401
    assert anonymous.get('/api/admin/crm/orgs').status_code == 401


def test_platform_admin_manages_other_organizations_and_assigns_admins(crm, monkeypatch):  # noqa: F811
    monkeypatch.setenv('PLATFORM_ADMIN_EMAILS', 'user1@example.com')
    assert len(crm.client.get('/api/admin/crm/orgs').get_json()['organizations']) == 3
    assert _save(crm, 'second-org-token', url='/api/admin/crm/orgs/2/wealthbox/credentials').status_code == 200
    assert _token(2) == 'second-org-token'
    assert _token(1) == 'test-wealthbox-token'
    setup = crm.client.get('/api/admin/crm/orgs/2')
    assert setup.get_json()['connections'][0]['credentials_configured'] is True
    assert 'second-org-token' not in setup.get_data(as_text=True)

    users = crm.client.get('/api/admin/crm/orgs/2/users').get_json()['users']
    assert [user['id'] for user in users] == [2]
    mismatch = crm.client.put('/api/admin/crm/orgs/2/users/3/admin', json={'is_org_admin': True}, headers=CSRF)
    assert mismatch.status_code == 404
    invalid = crm.client.put('/api/admin/crm/orgs/2/users/2/admin', json={'is_org_admin': 'yes'}, headers=CSRF)
    assert invalid.status_code == 400
    assert crm.client.get('/api/admin/crm/orgs/999').status_code == 404

    for value in (True, False):
        response = crm.client.put('/api/admin/crm/orgs/2/users/2/admin', json={'is_org_admin': value}, headers=CSRF)
        assert response.status_code == 200
        assert response.get_json()['is_org_admin'] is value
        crm.sign_in(2)
        assert crm.client.get('/api/crm/setup').status_code == (200 if value else 403)
        crm.sign_in(1)

    assert crm.client.delete('/api/admin/crm/orgs/2/wealthbox/credentials', headers=CSRF).status_code == 200
    assert _token(2) is None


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
def test_customer_billing_requires_administrator(crm, monkeypatch, method, path):  # noqa: F811
    from src.billing import services

    monkeypatch.setattr(services, 'customer_summary', lambda org: {'organization_id': org})
    monkeypatch.setattr(services, 'usage_totals', lambda org: {})
    monkeypatch.setattr(services, 'list_invoices', lambda org: [])
    monkeypatch.setattr(services, 'create_setup_session', lambda org, **kw: {'organization_id': org})
    monkeypatch.setattr(services, 'create_portal_session', lambda org: {'organization_id': org})

    def call():
        return getattr(crm.client, method)(path, headers=CSRF)

    assert call().status_code == 403
    _admin()
    assert call().status_code == 200
    crm.sign_in(2)
    assert call().status_code == 403
    monkeypatch.setenv('PLATFORM_ADMIN_EMAILS', 'user2@example.com')
    assert call().status_code == 200


def test_commercial_access_required_to_save_but_not_remove(crm, monkeypatch):  # noqa: F811
    from src.billing.entitlement import EntitlementError

    def deny(*_a, **_k):
        raise EntitlementError(1, reason='missing_plan_and_payment_method')

    _admin()
    monkeypatch.setattr('src.billing.hooks.require_commercial_access', deny)
    assert _save(crm, 'new-token').status_code == 403
    assert _token(1) == 'test-wealthbox-token'
    assert crm.client.delete('/api/crm/wealthbox/credentials', headers=CSRF).status_code == 200


def test_registered_provider_verifier_is_used(crm):  # noqa: F811
    from src.api.crm.factory import CrmProviderFactory
    from src.api.crm.models import CrmVerification

    verified = []

    class Verifier:
        def __init__(self, token):
            self.token = token

        def verify(self):
            verified.append(self.token)
            return CrmVerification(CrmAccount('77', 'Custom CRM'))

    class CustomProvider(CrmProviderFactory):
        provider = 'custom'
        label = 'Custom CRM'

        def create_client(self, credentials):
            raise AssertionError('Verification must not build a contact client')

        def create_verifier(self, credentials):
            return Verifier(credentials)

    crm.factory.register(CustomProvider())
    _admin()
    providers = crm.client.get('/api/crm/setup').get_json()['providers']
    assert {'provider': 'custom', 'provider_label': 'Custom CRM'} in providers
    assert _save(crm, 'custom-token', url='/api/crm/custom/credentials').status_code == 200
    assert verified == ['custom-token']
    assert CrmSettings.query.filter_by(organization_id=1, provider='custom').one().external_account_id == '77'
    assert CrmContactExtract.query.count() == 0


def test_token_without_contacts_access_keeps_existing_token(crm):  # noqa: F811
    _admin()
    crm.fake.contacts_error = CrmError('CRM_CREDENTIALS_REJECTED', 'Wealthbox rejected the access token.')
    assert _save(crm, 'no-contacts-access').status_code == 502
    assert _token(1) == 'test-wealthbox-token'


def test_wealthbox_verifier_checks_account_and_contacts_access():
    from src.api.crm.wealthbox_provider import WealthboxProviderFactory, WealthboxTokenVerifier

    account = {'current_user': {'account': 10}, 'accounts': [{'id': 10, 'name': 'Firm'}]}
    client, http, _ = _wealthbox([_response(data=account), _response(data={'contacts': []})])
    assert WealthboxTokenVerifier(client).verify().account == CrmAccount('10', 'Firm')
    assert [call.args[0].rsplit('/', 1)[1] for call in http.get.call_args_list] == ['me', 'contacts']
    assert http.get.call_args.kwargs['params'] == {'page': 1, 'per_page': 1}

    client, _, _ = _wealthbox([_response(data=account), _response(403)])
    with pytest.raises(CrmError) as exc:
        WealthboxTokenVerifier(client).verify()
    assert exc.value.code == 'CRM_CREDENTIALS_REJECTED'

    client, _, _ = _wealthbox([_response(data=account), _response(data={})])
    with pytest.raises(CrmError) as exc:
        WealthboxTokenVerifier(client).verify()
    assert exc.value.code == 'CRM_INVALID_RESPONSE'
    assert isinstance(WealthboxProviderFactory().create_verifier('token'), WealthboxTokenVerifier)
