"""CRM extraction, Wealthbox mapping, and organization isolation."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import MagicMock

import pytest
from cryptography.fernet import Fernet
from flask.sessions import SecureCookieSessionInterface
from sqlalchemy.exc import IntegrityError

from src.api.app import create_app
from src.api.config import Config
from src.api.crm.credentials import DatabaseCrmCredentialProvider
from src.api.crm.factory import CrmClientFactory, CrmProviderFactory
from src.api.crm.models import CanonicalCrmContact, CrmAccount, CrmError, CrmVerification
from src.api.crm.pull_service import CrmPullService
from src.api.crm.wealthbox_client import WealthboxCrmClient
from src.api.crypto import encrypt_token
from src.api.extensions import db
from src.api.models import CrmContactExtract, CrmCredential, CrmPullRun, CrmSettings, Organization, User
from src.billing.models import PlatformAdmin
from src.env import env_config

CSRF = {'X-CSRF-Token': 'test-csrf'}


def _hash(value: str) -> str:
    return hashlib.sha256(value.strip().lower().encode()).hexdigest()


class FakeClient:
    def __init__(self, provider: str = 'wealthbox'):
        self.provider_name = provider
        self.account = CrmAccount('10', 'Example Wealth')
        self.contacts = [self.contact('1')]
        self.error: Exception | None = None
        self.contacts_error: Exception | None = None
        self.calls = 0

    def contact(self, contact_id: str) -> CanonicalCrmContact:
        return CanonicalCrmContact(
            contact_id=contact_id,
            name=f'Contact {contact_id}',
            contact_type='Person',
            source=f'{self.provider_name}_api',
            email_addresses=['  Person@Example.COM ', ''],
            primary_phone=' (555) 555-5555 ',
        )

    def fetch_account(self) -> CrmAccount:
        self.calls += 1
        if self.error:
            raise self.error
        return self.account

    def fetch_contacts(self) -> list[CanonicalCrmContact]:
        return self.contacts


class FakeVerifier:
    def __init__(self, client: FakeClient):
        self.client = client

    def verify(self) -> CrmVerification:
        account = self.client.fetch_account()
        if self.client.contacts_error:
            raise self.client.contacts_error
        return CrmVerification(account=account)


class FakeProvider(CrmProviderFactory):
    def __init__(self, provider, label, build):
        self.provider = provider
        self.label = label
        self.build = build

    def create_client(self, credentials):
        return self.build(credentials)

    def create_verifier(self, credentials):
        return FakeVerifier(self.build(credentials))


@pytest.fixture
def crm(monkeypatch):
    monkeypatch.setitem(env_config, 'FLASK_ENV', 'development')
    monkeypatch.setitem(env_config, 'SESSION_BACKEND', 'sqlalchemy')
    monkeypatch.setattr('src.api.app.init_limiter', lambda app: None)

    class CrmConfig(Config):
        TESTING = True
        SECRET_KEY = 'test-signing-key'
        RATELIMIT_ENABLED = False
        SQLALCHEMY_DATABASE_URI = 'sqlite://'
        SQLALCHEMY_ENGINE_OPTIONS: ClassVar[dict] = {}
        EXTRACTION_PORTAL_FERNET_KEY = Fernet.generate_key().decode()
        EXTRACTION_PORTAL_FERNET_PREVIOUS_KEYS: ClassVar[list] = []

    app = create_app(CrmConfig)
    app.session_interface = SecureCookieSessionInterface()
    monkeypatch.setattr('src.billing.hooks.require_commercial_access', lambda *a, **k: None)
    monkeypatch.setenv('PLATFORM_ADMIN_EMAILS', '')
    monkeypatch.setenv('PLATFORM_ADMIN_MS_OIDS', '')

    fake = FakeClient()
    other = FakeClient('other')
    factory = CrmClientFactory()
    tokens: list[str] = []

    def build(token):
        tokens.append(token)
        return fake

    factory.register(FakeProvider('wealthbox', 'Wealthbox', build))
    factory.register(FakeProvider('other', 'Other CRM', lambda token: other))

    class Credentials:
        def has_credentials(self, organization_id, provider):
            if provider == 'other':
                return True
            return DatabaseCrmCredentialProvider(db.session).has_credentials(organization_id, provider)

        def get_credentials(self, organization_id, provider):
            if provider == 'other':
                return 'other-token'
            return DatabaseCrmCredentialProvider(db.session).get_credentials(organization_id, provider)

    app.extensions['crm_factory'] = factory
    app.extensions['crm_service_builder'] = lambda: CrmPullService(factory, Credentials(), db.session)

    with app.app_context():
        tables = [
            Organization.__table__,
            User.__table__,
            CrmSettings.__table__,
            CrmCredential.__table__,
            PlatformAdmin.__table__,
            CrmPullRun.__table__,
            CrmContactExtract.__table__,
        ]
        db.metadata.create_all(bind=db.engine, tables=tables)
        for i in (1, 2, 3):
            db.session.add(Organization(id=i, name=f'Org {i}', ms_tenant_id=f'00000000-0000-0000-0000-00000000000{i}'))
            db.session.add(
                User(
                    id=i,
                    organization_id=i,
                    email=f'user{i}@example.com',
                    display_name=f'User {i}',
                    ms_oid=f'00000000-0000-0000-0000-00000000001{i}',
                )
            )
        db.session.flush()
        for i in (1, 2):
            db.session.add(
                CrmSettings(
                    organization_id=i,
                    provider='wealthbox',
                    status='connected',
                    auth_type='personal_token',
                    credential_ref=None,
                )
            )
        db.session.flush()
        first = CrmSettings.query.filter_by(organization_id=1, provider='wealthbox').one()
        db.session.add(
            CrmCredential(
                crm_settings_id=first.id, access_token_enc=encrypt_token('test-wealthbox-token'), updated_by_user_id=1
            )
        )
        db.session.commit()

        client = app.test_client()

        def sign_in(org: int = 1):
            with client.session_transaction() as session:
                session.update(user_id=org, organization_id=org, csrf_token='test-csrf')

        sign_in()
        yield SimpleNamespace(
            app=app, client=client, fake=fake, other=other, sign_in=sign_in, factory=factory, tokens=tokens
        )
        db.session.remove()
        db.metadata.drop_all(bind=db.engine, tables=list(reversed(tables)))
        db.engine.dispose()


def _pull(crm, provider='wealthbox', **extra):
    body = dict(extra)
    if provider is not None:
        body['provider'] = provider
    return crm.client.post('/api/crm/pull', json=body, headers=CSRF)


def _add_other(org=1):
    db.session.add(
        CrmSettings(
            organization_id=org, provider='other', status='connected', auth_type='personal_token', credential_ref='x'
        )
    )
    db.session.commit()


def test_pull_saves_hashed_contacts_and_replaces_only_selected_snapshot(crm):
    _add_other()
    db.session.add(
        CrmContactExtract(
            organization_id=2,
            provider='wealthbox',
            contact_id='other-org',
            name='Other Org',
            contact_type='Person',
            tags='[]',
            email_addresses='[]',
            source='wealthbox_api',
            ingested_at=datetime.now(UTC),
            pulled_at=datetime.now(UTC),
        )
    )
    db.session.commit()
    assert _pull(crm, 'other').status_code == 200

    response = _pull(crm, organization_id=2, user_id=2)
    assert response.status_code == 200
    body = response.get_json()
    assert body['provider'] == 'wealthbox' and body['contact_count'] == 1
    row = db.session.get(CrmContactExtract, (1, 'wealthbox', '1'))
    assert json.loads(row.email_addresses) == [_hash('person@example.com')]
    assert row.primary_phone == _hash('(555) 555-5555')
    assert row.pulled_by_user_id == 1
    assert row.pull_run_id == body['pull_run_id']

    crm.fake.contacts = [crm.fake.contact('2')]
    assert _pull(crm).status_code == 200
    db.session.expire_all()
    keys = {(r.organization_id, r.provider, r.contact_id) for r in CrmContactExtract.query.all()}
    assert keys == {(1, 'wealthbox', '2'), (1, 'other', '1'), (2, 'wealthbox', 'other-org')}

    settings = CrmSettings.query.filter_by(organization_id=1, provider='wealthbox').one()
    assert settings.status == 'connected'
    assert settings.last_pull_status == 'succeeded'
    assert settings.external_account_id == '10'
    assert settings.external_account_name == 'Example Wealth'
    runs = CrmPullRun.query.filter_by(organization_id=1, provider='wealthbox').order_by(CrmPullRun.id).all()
    assert [r.status for r in runs] == ['succeeded', 'succeeded']
    assert all(r.finished_at is not None and r.contact_count == 1 for r in runs)


def test_status_and_history_are_scoped_and_hide_credentials(crm):
    status = crm.client.get('/api/crm/status')
    assert status.status_code == 200
    entry = status.get_json()[0]
    assert entry['provider_label'] == 'Wealthbox'
    assert entry['credentials_configured'] is True
    text = status.get_data(as_text=True)
    assert 'test-wealthbox-token' not in text and 'access_token' not in text

    assert _pull(crm).status_code == 200
    history = crm.client.get('/api/crm/pulls?provider=wealthbox&page=1&per_page=1').get_json()
    assert history['total'] == 1
    assert history['pulls'][0]['triggered_by'] == 'User 1'

    crm.sign_in(2)
    assert crm.client.get('/api/crm/pulls').get_json()['pulls'] == []
    status2 = crm.client.get('/api/crm/status').get_json()
    assert status2[0]['credentials_configured'] is False
    assert status2[0]['contact_count'] == 0

    crm.sign_in(3)
    assert crm.client.get('/api/crm/status').get_json() == []
    assert _pull(crm, None).status_code == 400
    run = CrmPullRun.query.filter_by(organization_id=3).one()
    assert run.status == 'failed' and run.crm_settings_id is None


def test_other_organization_cannot_use_shared_token(crm):
    crm.sign_in(2)
    response = _pull(crm)
    assert response.status_code == 503
    assert crm.fake.calls == 0
    assert CrmPullRun.query.filter_by(organization_id=2).one().error_code == 'CRM_CREDENTIALS_MISSING'


def test_missing_token_and_disabled_crm(crm):
    CrmCredential.query.delete()
    db.session.commit()
    assert crm.client.get('/api/crm/status').get_json()[0]['credentials_configured'] is False
    assert _pull(crm).status_code == 503

    settings = CrmSettings.query.filter_by(organization_id=1).one()
    settings.status = 'disabled'
    db.session.add(
        CrmCredential(
            crm_settings_id=settings.id, access_token_enc=encrypt_token('test-wealthbox-token'), updated_by_user_id=1
        )
    )
    db.session.commit()
    assert _pull(crm).status_code == 400
    db.session.refresh(settings)
    assert settings.status == 'disabled'
    assert crm.fake.calls == 0
    assert [r.status for r in CrmPullRun.query.all()] == ['failed', 'failed']


def test_failed_pulls_preserve_previous_snapshot(crm, monkeypatch):
    assert _pull(crm).status_code == 200

    crm.fake.error = CrmError('CRM_CREDENTIALS_REJECTED', 'Wealthbox rejected the access token.', 502)
    response = _pull(crm)
    assert response.status_code == 502
    settings = CrmSettings.query.filter_by(organization_id=1).one()
    assert settings.status == 'reauth_required'
    assert settings.last_pull_status == 'failed'

    crm.fake.error = None
    crm.fake.account = CrmAccount('99', 'Different account')
    assert _pull(crm).status_code == 409

    crm.fake.account = CrmAccount('10', 'Example Wealth')
    crm.fake.contacts = [crm.fake.contact('2')]
    crm.fake.contacts[0].name = None
    response = _pull(crm)
    assert response.status_code == 500
    assert 'INSERT' not in response.get_data(as_text=True)

    db.session.expire_all()
    assert [r.contact_id for r in CrmContactExtract.query.filter_by(organization_id=1)] == ['1']
    runs = CrmPullRun.query.order_by(CrmPullRun.id).all()
    assert [r.status for r in runs] == ['succeeded', 'failed', 'failed', 'failed']
    assert settings.status == 'error'


def test_multiple_providers_and_unique_constraint(crm):
    _add_other()
    assert _pull(crm, None).status_code == 400
    assert _pull(crm, 'other').status_code == 200
    db.session.add(CrmSettings(organization_id=1, provider='other', status='connected', auth_type='personal_token'))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_interrupted_and_concurrent_pulls(crm):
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
    assert _pull(crm).status_code == 409
    assert crm.fake.calls == 0

    run.started_at = datetime.now(UTC) - timedelta(minutes=5)
    db.session.commit()
    history = crm.client.get('/api/crm/pulls').get_json()['pulls']
    interrupted = next(r for r in history if r['id'] == run.id)
    assert interrupted['status'] == 'failed'
    assert interrupted['error_code'] == 'CRM_INTERRUPTED'
    assert _pull(crm).status_code == 200


def test_pull_requires_login_and_commercial_access(crm, monkeypatch):
    from src.billing.entitlement import EntitlementError

    def deny(*_a, **_k):
        raise EntitlementError(1, reason='missing_plan_and_payment_method')

    monkeypatch.setattr('src.billing.hooks.require_commercial_access', deny)
    assert _pull(crm).status_code == 403
    assert crm.fake.calls == 0

    anonymous = crm.app.test_client()
    assert anonymous.get('/api/crm/status').status_code == 401
    assert anonymous.get('/api/crm/pulls').status_code == 401


def test_pull_does_not_start_pipeline(crm, monkeypatch):
    from src.api import pipeline

    calls = []
    for name in dir(pipeline):
        if name.startswith(('start_', 'run_')) and callable(getattr(pipeline, name)):
            monkeypatch.setattr(pipeline, name, lambda *a, _n=name, **k: calls.append(_n))
    assert _pull(crm).status_code == 200
    assert calls == []


def test_factory_registers_wealthbox_and_rejects_unknown():
    from flask import Flask

    from src.api.crm.container import build_crm_service

    app = Flask(__name__)
    with app.app_context():
        service = build_crm_service()
    assert isinstance(service._factory.create('wealthbox', 'token'), WealthboxCrmClient)
    with pytest.raises(CrmError):
        service._factory.create('unknown', 'token')


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def _response(status=200, data=None, headers=None):
    return SimpleNamespace(status_code=status, json=lambda: data, headers=headers or {})


def _wealthbox(responses):
    http = MagicMock()
    http.get.side_effect = responses
    clock = Clock()
    return WealthboxCrmClient('secret-token', http=http, clock=clock, sleep=clock.sleep), http, clock


PERSON = {
    'id': 1,
    'type': 'Person',
    'first_name': 'Kevin',
    'last_name': 'Anderson',
    'email_addresses': [{'address': 'kevin@example.com'}, {'address': 'k@example.org'}],
    'phone_numbers': [{'address': '111', 'principal': False}, {'address': '222', 'principal': True}],
    'tags': [{'name': 'Clients'}, {'name': 'HNW'}],
    'household': {'name': 'The Andersons', 'id': 0, 'title': 'Head'},
    'assigned_to': 7,
    'client_since': '2002-05-21',
    'custom_fields': [{'name': 'Spending', 'value': '125.50'}],
}


def test_wealthbox_mapping():
    rows = [
        PERSON,
        {'id': 2, 'type': 'Organization', 'name': 'Acme', 'phone_numbers': [{'address': '333'}]},
        {'id': 3, 'type': 'Household', 'name': 'Household'},
        {'id': 4, 'type': 'Trust', 'name': 'Trust'},
        {'type': 'Person', 'name': 'No id'},
        {'id': 6, 'type': 'Person'},
    ]
    client, http, _ = _wealthbox([_response(data={'contacts': rows})])
    person, company = client.fetch_contacts()
    assert person == CanonicalCrmContact(
        contact_id='1',
        name='Kevin Anderson',
        first_name='Kevin',
        last_name='Anderson',
        contact_type='Person',
        tags=['Clients', 'HNW'],
        email_addresses=['kevin@example.com', 'k@example.org'],
        primary_phone='222',
        household_name='The Andersons',
        household_id='0',
        household_role='Head',
        assigned_to='7',
        client_since='2002-05-21',
        spending=125.5,
        source='wealthbox_api',
        raw_file_ref='wealthbox://contacts',
    )
    assert company.name == 'Acme' and company.contact_type == 'Company'
    assert company.primary_phone == '333'
    assert http.get.call_args.kwargs['headers']['ACCESS_TOKEN'] == 'secret-token'
    assert 'secret-token' not in http.get.call_args.args[0]


def test_wealthbox_pagination_and_account():
    first = [{'id': i, 'type': 'Person', 'name': f'P{i}'} for i in range(1, 101)]
    client, http, clock = _wealthbox(
        [
            _response(data={'current_user': {'account': 10}, 'accounts': [{'id': 10, 'name': 'Firm'}]}),
            _response(data={'contacts': first}),
            _response(data={'contacts': [{'id': 101, 'type': 'Person', 'name': 'Last'}]}),
        ]
    )
    assert client.fetch_account() == CrmAccount('10', 'Firm')
    assert len(client.fetch_contacts()) == 101
    assert [c.kwargs['params'] for c in http.get.call_args_list[1:]] == [
        {'page': 1, 'per_page': 100},
        {'page': 2, 'per_page': 100},
    ]
    assert clock.sleeps == [1.0, 1.0]


def test_wealthbox_retries_rate_limit_and_reports_rejected_token():
    client, http, clock = _wealthbox(
        [_response(429, headers={'Retry-After': '2'}), _response(data={'contacts': []}), _response(401)]
    )
    assert client.fetch_contacts() == []
    assert 2.0 in clock.sleeps
    with pytest.raises(CrmError) as exc:
        client.fetch_account()
    assert exc.value.code == 'CRM_CREDENTIALS_REJECTED'
    assert http.get.call_count == 3


def test_wealthbox_stops_before_timeout():
    client, _, _ = _wealthbox([_response(429, headers={'Retry-After': '120'})])
    with pytest.raises(CrmError) as exc:
        client.fetch_contacts()
    assert exc.value.code == 'CRM_TIMEOUT'
