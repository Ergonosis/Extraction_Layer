"""Shared fixtures and fakes for CRM tests."""

from contextlib import contextmanager
from types import SimpleNamespace
from typing import ClassVar

from cryptography.fernet import Fernet
from flask.sessions import SecureCookieSessionInterface

from src.api.app import create_app
from src.api.config import Config
from src.api.crm.credentials import DatabaseCrmCredentialProvider
from src.api.crm.factory import CrmClientFactory, CrmProviderFactory
from src.api.crm.models import CanonicalCrmContact, CrmAccount, CrmVerification
from src.api.crm.pull_service import CrmPullService
from src.api.crypto import encrypt_token
from src.api.extensions import db
from src.api.models import CrmContactExtract, CrmCredential, CrmPullRun, CrmSettings, Organization, User
from src.billing.models import PlatformAdmin
from src.env import env_config

CSRF = {'X-CSRF-Token': 'test-csrf'}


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


@contextmanager
def crm_app(monkeypatch):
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


def pull(crm, provider='wealthbox', **extra):
    body = dict(extra)
    if provider is not None:
        body['provider'] = provider
    return crm.client.post('/api/crm/pull', json=body, headers=CSRF)


def make_admin(org=1):
    user = db.session.get(User, org)
    user.is_org_admin = True
    db.session.commit()
