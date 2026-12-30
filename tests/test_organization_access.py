"""Membership-restricted login, role limits, and user removal."""

from src.api.extensions import db
from src.api.models import (
    CrmPullRun,
    Integration,
    MsGraphCredential,
    MsGraphPermission,
    Organization,
    PlaidCredential,
    User,
)
from tests.organization_helpers import CSRF, TENANT_C, invitation_token, invite, login_error


def test_login_requires_existing_organization_and_membership(portal):
    client = portal.client_for()
    assert login_error(portal.sso(client, oid='x', tid=TENANT_C)) == 'organization_not_found'
    assert Organization.query.count() == 2
    assert login_error(portal.sso(client, oid='stranger')) == 'not_invited'
    assert client.get('/api/auth/me').status_code == 401
    assert User.query.count() == 5
    assert login_error(portal.sso(client, oid='oid-member', email='member@example.com')) is None
    assert client.get('/api/auth/me').get_json()['id'] == 3


def test_role_and_organization_restrictions(portal):
    member, admin, platform = portal.client_for(3), portal.client_for(2), portal.client_for(1)
    assert member.get('/api/organization/members').status_code == 403
    assert invite(member).status_code == 403
    assert invite(admin, role='org_admin').status_code == 403
    assert invite(admin, url='/api/admin/organizations/2/invitations').status_code == 403
    assert admin.post('/api/organization/invitations', json={'email': 'x@example.com'}).status_code == 403

    beta = invite(platform, 'b@example.com', url='/api/admin/organizations/2/invitations').get_json()
    assert admin.delete(f'/api/organization/invitations/{beta["id"]}', headers=CSRF).status_code == 404
    assert admin.post(f'/api/organization/invitations/{beta["id"]}/resend', headers=CSRF).status_code == 404
    assert admin.delete('/api/organization/members/4', headers=CSRF).status_code == 404

    promoted = invite(platform, 'c@example.com', url='/api/admin/organizations/1/invitations', role='org_admin')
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
    assert login_error(portal.sso(portal.client_for(), oid='oid-member', email='member@example.com')) == 'not_invited'

    stale = portal.app.test_client()
    with stale.session_transaction() as session:
        session.update(user_id=3, organization_id=1, session_version=0)
    invitation = invite(admin, 'member@example.com').get_json()
    returning = portal.client_for()
    assert (
        login_error(
            portal.sso(returning, oid='oid-member', email='member@example.com', token=invitation_token(invitation))
        )
        is None
    )
    assert returning.get('/api/auth/me').get_json()['id'] == 3
    assert stale.get('/api/auth/me').status_code == 401
