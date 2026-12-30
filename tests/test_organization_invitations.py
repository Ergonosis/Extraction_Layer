"""Organization creation and invitation lifecycle."""

import logging
from datetime import UTC, datetime, timedelta

from src.api.extensions import db
from src.api.models import Organization, OrganizationInvitation
from src.api.organizations import email as invitation_email
from src.env import env_config
from tests.organization_helpers import CSRF, TENANT_B, TENANT_C, invitation_token, invite, login_error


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
    token = invitation_token(invitation)
    assert OrganizationInvitation.query.one().token_hash != token
    assert platform.post('/api/admin/organizations', json=body, headers=CSRF).status_code == 409
    for field, value in (('name', ''), ('ms_tenant_id', 'nope'), ('admin_email', 'bad')):
        invalid = {**body, 'ms_tenant_id': '00000000-0000-0000-0000-0000000000d1', field: value}
        assert platform.post('/api/admin/organizations', json=invalid, headers=CSRF).status_code == 400
    assert Organization.query.count() == 3

    owner = portal.client_for()
    assert login_error(portal.sso(owner, oid='oid-owner', tid=TENANT_C, email='owner@gamma.com', token=token)) is None
    me = owner.get('/api/auth/me').get_json()
    assert me['is_org_admin'] is True
    assert me['organization']['name'] == 'Gamma'


def test_invitation_acceptance_is_single_use_and_bound_to_tenant_and_email(portal):
    admin = portal.client_for(2)
    invitation = invite(admin, 'New@Example.com').get_json()
    token = invitation_token(invitation)
    assert invite(admin, 'new@example.com').status_code == 409
    assert invite(admin, 'member@example.com').status_code == 409

    client = portal.client_for()
    assert client.post('/api/auth/invitation', json={'token': token}, headers=CSRF).status_code == 200
    assert OrganizationInvitation.query.one().status == 'pending'
    assert login_error(portal.sso(portal.client_for(), oid='n', tid=TENANT_B, token=token)) == 'invitation_tenant'
    assert login_error(portal.sso(portal.client_for(), oid='n', tid=TENANT_C, token=token)) == 'invitation_tenant'
    assert login_error(portal.sso(portal.client_for(), oid='n', email='other@example.com', token=token)) == (
        'invitation_email'
    )
    assert login_error(portal.sso(portal.client_for(), oid='n')) == 'not_invited'

    accepted = portal.client_for()
    assert login_error(portal.sso(accepted, oid='n', token=token)) is None
    assert accepted.get('/api/auth/me').get_json()['is_org_admin'] is False
    assert OrganizationInvitation.query.one().status == 'accepted'
    reuse = portal.client_for().post('/api/auth/invitation', json={'token': token}, headers=CSRF)
    assert reuse.status_code == 400


def test_resend_revoke_and_expiration(portal):
    admin = portal.client_for(2)
    first = invite(admin).get_json()
    resent = admin.post(f'/api/organization/invitations/{first["id"]}/resend', headers=CSRF).get_json()
    anon = portal.client_for()
    assert anon.post('/api/auth/invitation', json={'token': invitation_token(first)}, headers=CSRF).status_code == 400
    assert anon.post('/api/auth/invitation', json={'token': invitation_token(resent)}, headers=CSRF).status_code == 200

    row = db.session.get(OrganizationInvitation, first['id'])
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.session.commit()
    assert anon.post('/api/auth/invitation', json={'token': invitation_token(resent)}, headers=CSRF).status_code == 400
    assert admin.get('/api/organization/members').get_json()['invitations'] == []

    again = invite(admin)
    assert again.status_code == 201
    again = again.get_json()
    assert admin.delete(f'/api/organization/invitations/{again["id"]}', headers=CSRF).status_code == 200
    assert anon.post('/api/auth/invitation', json={'token': invitation_token(again)}, headers=CSRF).status_code == 400


def test_production_email_failure_is_reported_without_logging_links(portal, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setitem(env_config, 'FLASK_ENV', 'production')
    admin = portal.client_for(2)
    failed = invite(admin).get_json()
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
