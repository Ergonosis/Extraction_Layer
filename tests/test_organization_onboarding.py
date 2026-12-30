"""Organization onboarding, invitations, and membership-restricted login."""

import importlib
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import ClassVar
from urllib.parse import parse_qs, urlparse

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from cryptography.fernet import Fernet
from flask.sessions import SecureCookieSessionInterface

from src.api.app import create_app
from src.api.config import Config
from src.api.extensions import db
from src.api.models import (
    CrmPullRun,
    Integration,
    MsGraphCredential,
    MsGraphPermission,
    Organization,
    OrganizationInvitation,
    PlaidCredential,
    User,
)
from src.api.organizations import email as invitation_email
from src.billing.models import OrganizationBilling
from src.env import env_config

CSRF = {'X-CSRF-Token': 'test-csrf'}
TENANT_A = '00000000-0000-0000-0000-0000000000a1'
TENANT_B = '00000000-0000-0000-0000-0000000000b1'
TENANT_C = '00000000-0000-0000-0000-0000000000c1'


@pytest.fixture
def portal(monkeypatch):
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


def _token(invitation):
    return parse_qs(urlparse(invitation['dev_invitation_link']).fragment)['token'][0]


def _invite(client, email='new@example.com', url='/api/organization/invitations', **extra):
    return client.post(url, json={'email': email, **extra}, headers=CSRF)


def _error(response):
    return parse_qs(urlparse(response.headers['Location']).query).get('error', [None])[0]


def test_platform_admin_creates_organization_with_admin_invitation(portal):
    body = {'name': 'Gamma', 'ms_tenant_id': TENANT_C.upper(), 'admin_email': ' Owner@Gamma.com '}
    assert portal.client_for(2).post('/api/admin/organizations', json=body, headers=CSRF).status_code == 403
    platform = portal.client_for(1)
    response = platform.post('/api/admin/organizations', json=body, headers=CSRF)
    assert response.status_code == 201
    data = response.get_json()
    assert data['organization']['ms_tenant_id'] == TENANT_C
    invitation = data['invitation']
    assert (invitation['email'], invitation['role'], invitation['delivery_status']) == (
        'owner@gamma.com',
        'org_admin',
        'captured',
    )
    token = _token(invitation)
    assert OrganizationInvitation.query.one().token_hash != token
    assert platform.post('/api/admin/organizations', json=body, headers=CSRF).status_code == 409
    for field, value in (('name', ''), ('ms_tenant_id', 'nope'), ('admin_email', 'bad')):
        invalid = {**body, 'ms_tenant_id': '00000000-0000-0000-0000-0000000000d1', field: value}
        assert platform.post('/api/admin/organizations', json=invalid, headers=CSRF).status_code == 400
    assert Organization.query.count() == 3

    owner = portal.client_for()
    assert _error(portal.sso(owner, oid='oid-owner', tid=TENANT_C, email='owner@gamma.com', token=token)) is None
    me = owner.get('/api/auth/me').get_json()
    assert me['is_org_admin'] is True
    assert me['organization']['name'] == 'Gamma'


def test_login_requires_existing_organization_and_membership(portal):
    client = portal.client_for()
    assert _error(portal.sso(client, oid='x', tid=TENANT_C)) == 'organization_not_found'
    assert Organization.query.count() == 2
    assert _error(portal.sso(client, oid='stranger')) == 'not_invited'
    assert client.get('/api/auth/me').status_code == 401
    assert User.query.count() == 5
    assert _error(portal.sso(client, oid='oid-member', email='member@example.com')) is None
    assert client.get('/api/auth/me').get_json()['id'] == 3


def test_invitation_acceptance_is_single_use_and_bound_to_tenant_and_email(portal):
    admin = portal.client_for(2)
    invitation = _invite(admin, 'New@Example.com').get_json()
    token = _token(invitation)
    assert _invite(admin, 'new@example.com').status_code == 409
    assert _invite(admin, 'member@example.com').status_code == 409

    client = portal.client_for()
    assert client.post('/api/auth/invitation', json={'token': token}, headers=CSRF).status_code == 200
    assert OrganizationInvitation.query.one().status == 'pending'
    assert _error(portal.sso(portal.client_for(), oid='n', tid=TENANT_B, token=token)) == 'invitation_tenant'
    assert _error(portal.sso(portal.client_for(), oid='n', tid=TENANT_C, token=token)) == 'invitation_tenant'
    assert _error(portal.sso(portal.client_for(), oid='n', email='other@example.com', token=token)) == (
        'invitation_email'
    )
    assert _error(portal.sso(portal.client_for(), oid='n')) == 'not_invited'

    accepted = portal.client_for()
    assert _error(portal.sso(accepted, oid='n', token=token)) is None
    assert accepted.get('/api/auth/me').get_json()['is_org_admin'] is False
    assert OrganizationInvitation.query.one().status == 'accepted'
    reuse = portal.client_for().post('/api/auth/invitation', json={'token': token}, headers=CSRF)
    assert reuse.status_code == 400


def test_resend_revoke_and_expiration(portal):
    admin = portal.client_for(2)
    first = _invite(admin).get_json()
    resent = admin.post(f'/api/organization/invitations/{first["id"]}/resend', headers=CSRF).get_json()
    anon = portal.client_for()
    assert anon.post('/api/auth/invitation', json={'token': _token(first)}, headers=CSRF).status_code == 400
    assert anon.post('/api/auth/invitation', json={'token': _token(resent)}, headers=CSRF).status_code == 200

    row = db.session.get(OrganizationInvitation, first['id'])
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.session.commit()
    assert anon.post('/api/auth/invitation', json={'token': _token(resent)}, headers=CSRF).status_code == 400
    assert admin.get('/api/organization/members').get_json()['invitations'] == []

    again = _invite(admin)
    assert again.status_code == 201
    again = again.get_json()
    assert admin.delete(f'/api/organization/invitations/{again["id"]}', headers=CSRF).status_code == 200
    assert anon.post('/api/auth/invitation', json={'token': _token(again)}, headers=CSRF).status_code == 400


def test_role_and_organization_restrictions(portal):
    member, admin, platform = portal.client_for(3), portal.client_for(2), portal.client_for(1)
    assert member.get('/api/organization/members').status_code == 403
    assert _invite(member).status_code == 403
    assert _invite(admin, role='org_admin').status_code == 403
    assert _invite(admin, url='/api/admin/organizations/2/invitations').status_code == 403
    assert admin.post('/api/organization/invitations', json={'email': 'x@example.com'}).status_code == 403

    beta = _invite(platform, 'b@example.com', url='/api/admin/organizations/2/invitations').get_json()
    assert admin.delete(f'/api/organization/invitations/{beta["id"]}', headers=CSRF).status_code == 404
    assert admin.post(f'/api/organization/invitations/{beta["id"]}/resend', headers=CSRF).status_code == 404
    assert admin.delete('/api/organization/members/4', headers=CSRF).status_code == 404

    promoted = _invite(platform, 'c@example.com', url='/api/admin/organizations/1/invitations', role='org_admin')
    assert promoted.status_code == 201
    promoted_id = promoted.get_json()['id']
    assert admin.delete(f'/api/organization/invitations/{promoted_id}', headers=CSRF).status_code == 403
    assert admin.post(f'/api/organization/invitations/{promoted_id}/resend', headers=CSRF).status_code == 403

    assert admin.delete('/api/organization/members/5', headers=CSRF).status_code == 403
    assert admin.delete('/api/organization/members/1', headers=CSRF).status_code == 403
    assert admin.delete('/api/organization/members/2', headers=CSRF).status_code == 400
    assert platform.delete('/api/admin/organizations/1/members/1', headers=CSRF).status_code == 400
    assert platform.delete('/api/admin/organizations/1/members/5', headers=CSRF).status_code == 200


def test_removed_user_loses_access_and_needs_new_invitation(portal):
    plaid = Integration(organization_id=1, user_id=3, provider='plaid', status='connected')
    graph = Integration(organization_id=1, user_id=3, provider='msgraph', status='connected')
    db.session.add_all([plaid, graph])
    db.session.flush()
    db.session.add_all(
        [
            PlaidCredential(integration_id=plaid.id, access_token_enc=b'x', item_id='item'),
            MsGraphCredential(integration_id=graph.id, access_token_enc=b'x', refresh_token_enc=b'y'),
            MsGraphPermission(integration_id=graph.id, scope='User.Read', is_active=True),
            CrmPullRun(organization_id=1, triggered_by_user_id=3, status='succeeded'),
        ]
    )
    db.session.commit()

    member = portal.client_for(3)
    admin = portal.client_for(2)
    assert admin.delete('/api/organization/members/3', headers=CSRF).status_code == 200
    assert member.get('/api/auth/me').status_code == 401
    assert PlaidCredential.query.count() == 0
    assert MsGraphCredential.query.count() == 0
    assert MsGraphPermission.query.count() == 0
    assert CrmPullRun.query.count() == 1
    assert _error(portal.sso(portal.client_for(), oid='oid-member', email='member@example.com')) == 'not_invited'

    stale = portal.app.test_client()
    with stale.session_transaction() as session:
        session.update(user_id=3, organization_id=1, session_version=0)
    invitation = _invite(admin, 'member@example.com').get_json()
    returning = portal.client_for()
    assert _error(portal.sso(returning, oid='oid-member', email='member@example.com', token=_token(invitation))) is None
    assert returning.get('/api/auth/me').get_json()['id'] == 3
    assert stale.get('/api/auth/me').status_code == 401


def test_production_email_failure_is_reported_without_logging_links(portal, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setitem(env_config, 'FLASK_ENV', 'production')
    admin = portal.client_for(2)
    failed = _invite(admin).get_json()
    assert failed['delivery_status'] == 'failed'
    assert 'dev_invitation_link' not in failed

    sent = []
    monkeypatch.setenv('INVITATION_EMAIL_ENABLED', 'true')
    monkeypatch.setattr(invitation_email, 'smtp_configured', lambda: True)
    monkeypatch.setattr(invitation_email, 'send_smtp_email', lambda **kwargs: sent.append(kwargs))
    resent = admin.post(f'/api/organization/invitations/{failed["id"]}/resend', headers=CSRF).get_json()
    assert resent['delivery_status'] == 'sent'
    assert sent[0]['recipients'] == ['new@example.com']
    token = sent[0]['body'].split('#token=')[1].split()[0]
    assert token not in caplog.text


def test_billing_gates_extractions_but_not_invitations(portal):
    admin = portal.client_for(2)
    assert _invite(admin).status_code == 201
    save = admin.put('/api/crm/wealthbox/credentials', json={'access_token': 'abc'}, headers=CSRF)
    assert save.status_code == 403
    for url in ('/api/plaid/export', '/api/msgraph/export', '/api/crm/pull', '/api/upload'):
        assert admin.post(url, json={}, headers=CSRF).status_code == 403, url

    db.session.add(OrganizationBilling(organization_id=1, free_account=True, status='active'))
    db.session.commit()
    assert admin.post('/api/crm/pull', json={}, headers=CSRF).get_json()['error'] == 'CRM_NOT_CONFIGURED'


def test_migration_keeps_existing_users_active():
    migration = importlib.import_module('migrations.versions.005_crm_extracts')
    engine = sa.create_engine('sqlite://')
    with engine.begin() as connection:
        connection.execute(sa.text('CREATE TABLE organizations (id INTEGER PRIMARY KEY)'))
        connection.execute(sa.text('CREATE TABLE users (id INTEGER PRIMARY KEY)'))
        connection.execute(sa.text('INSERT INTO users (id) VALUES (1)'))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            row = connection.execute(sa.text('SELECT is_active, session_version, is_org_admin FROM users')).one()
            assert tuple(row) == (1, 0, 0)
            migration.downgrade()
        inspector = sa.inspect(connection)
        assert set(inspector.get_table_names()) == {'organizations', 'users'}
        assert [column['name'] for column in inspector.get_columns('users')] == ['id']
