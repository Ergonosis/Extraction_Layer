"""Shared portal setup and helpers for organization tests."""

from contextlib import contextmanager
from types import SimpleNamespace
from typing import ClassVar
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
from flask.sessions import SecureCookieSessionInterface

from src.api.app import create_app
from src.api.config import Config
from src.api.extensions import db
from src.api.models import Organization, User
from src.api.organizations import email as invitation_email
from src.env import env_config

CSRF = {'X-CSRF-Token': 'test-csrf'}
TENANT_A = '00000000-0000-0000-0000-0000000000a1'
TENANT_B = '00000000-0000-0000-0000-0000000000b1'
TENANT_C = '00000000-0000-0000-0000-0000000000c1'


@contextmanager
def portal_app(monkeypatch):
    monkeypatch.setitem(env_config, 'FLASK_ENV', 'development')
    monkeypatch.setitem(env_config, 'SESSION_BACKEND', 'sqlalchemy')
    monkeypatch.setattr('src.api.app.init_limiter', lambda app: None)
    monkeypatch.setattr('src.api.rate_limit.limiter.enabled', False)
    monkeypatch.setenv('PLATFORM_ADMIN_EMAILS', 'platform@example.com')
    monkeypatch.setenv('PLATFORM_ADMIN_MS_OIDS', '')
    monkeypatch.setenv('INVITATION_EMAIL_ENABLED', 'false')
    monkeypatch.setattr('src.api.auth.msal_client.authorization_url', lambda state: f'https://login.test/?s={state}')
    invitation_email.clear_captured_invitations()

    class OnboardingConfig(Config):
        TESTING = True
        SECRET_KEY = 'test-signing-key'
        RATELIMIT_ENABLED = False
        SQLALCHEMY_DATABASE_URI = 'sqlite://'
        SQLALCHEMY_ENGINE_OPTIONS: ClassVar[dict] = {}
        EXTRACTION_PORTAL_FERNET_KEY = Fernet.generate_key().decode()
        EXTRACTION_PORTAL_FERNET_PREVIOUS_KEYS: ClassVar[list] = []
        EXTRACTION_PORTAL_MSGRAPH_CLIENT_ID = 'client'
        EXTRACTION_PORTAL_MSGRAPH_CLIENT_SECRET = 'secret'
        MS_TENANT_ALLOWLIST: ClassVar[list] = []

    app = create_app(OnboardingConfig)
    app.session_interface = SecureCookieSessionInterface()
    with app.app_context():
        db.create_all()
        db.session.add_all(
            [
                Organization(id=1, name='Alpha', ms_tenant_id=TENANT_A),
                Organization(id=2, name='Beta', ms_tenant_id=TENANT_B),
            ]
        )
        for user_id, org, name, admin in (
            (1, 1, 'platform', False),
            (2, 1, 'admin', True),
            (3, 1, 'member', False),
            (4, 2, 'beta', True),
            (5, 1, 'second', True),
        ):
            db.session.add(
                User(
                    id=user_id,
                    organization_id=org,
                    email=f'{name}@example.com',
                    display_name=name,
                    ms_oid=f'oid-{name}',
                    is_org_admin=admin,
                )
            )
        db.session.commit()

        def client_for(user_id=None):
            client = app.test_client()
            with client.session_transaction() as session:
                session['csrf_token'] = 'test-csrf'
                if user_id is not None:
                    user = db.session.get(User, user_id)
                    session.update(
                        user_id=user.id, organization_id=user.organization_id, session_version=user.session_version
                    )
            return client

        def sso(client, *, oid, tid=TENANT_A, email='new@example.com', token=None):
            claims = {'id_token_claims': {'oid': oid, 'tid': tid, 'email': email, 'name': 'New User'}}
            monkeypatch.setattr('src.api.auth.msal_client.exchange_auth_code', lambda code: claims)
            if token is None:
                assert client.get('/api/auth/login').status_code == 302
            else:
                started = client.post('/api/auth/invitation', json={'token': token}, headers=CSRF)
                assert started.status_code == 200
            with client.session_transaction() as session:
                state = session['oauth_state']
            return client.get(f'/api/auth/callback?code=abc&state={state}')

        yield SimpleNamespace(app=app, client_for=client_for, sso=sso)
        db.session.remove()
        db.drop_all()
        db.engine.dispose()
        invitation_email.clear_captured_invitations()


def invitation_token(invitation):
    return parse_qs(urlparse(invitation['dev_invitation_link']).fragment)['token'][0]


def invite(client, email='new@example.com', url='/api/organization/invitations', **extra):
    return client.post(url, json={'email': email, **extra}, headers=CSRF)


def login_error(response):
    return parse_qs(urlparse(response.headers['Location']).query).get('error', [None])[0]
