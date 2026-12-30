"""Verify issue #21 Microsoft SSO backend (mocked MSAL + real shared-state DB).

Usage (from repo root):
  uv run python -m tests.integration.verify_portal_auth

Requires: extraction-portal-postgres (5434), extraction-portal-redis (6379).
"""

from __future__ import annotations

import os
import subprocess
import uuid
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]

# Dummy Entra app credentials for local verification (MSAL is mocked)
os.environ.setdefault('EXTRACTION_PORTAL_MSGRAPH_CLIENT_ID', 'verify-client-id')
os.environ.setdefault('EXTRACTION_PORTAL_MSGRAPH_CLIENT_SECRET', 'verify-client-secret')

REDIS_CONTAINER = 'extraction-portal-redis'
POSTGRES_CONTAINER = 'extraction-portal-postgres'


class CheckFailed(Exception):
    pass


def step(name: str) -> None:
    print(f'\n==> {name}')


def ok(msg: str) -> None:
    print(f'  PASS: {msg}')


def fail(msg: str) -> None:
    raise CheckFailed(msg)


def check_infra() -> None:
    step('Docker Postgres + Redis')
    from src.api.config import Config
    from src.env import env_config

    resources = [(POSTGRES_CONTAINER, '5434')]
    if 'redis' in (env_config['SESSION_BACKEND'], Config.RATELIMIT_STORAGE_BACKEND):
        resources.append((REDIS_CONTAINER, '6379'))
    for name, port in resources:
        ps = subprocess.run(
            ['docker', 'ps', '--filter', f'name=^{name}$', '--format', '{{.Names}}\t{{.Ports}}'],
            capture_output=True,
            text=True,
            check=False,
        )
        line = (ps.stdout or '').strip()
        if name not in line:
            fail(f'{name} is not running')
        if port not in line:
            fail(f'expected host port {port} for {name}, got: {line}')
        ok(line)


def _sid_from_client(client) -> str | None:
    with client.session_transaction() as sess:
        return getattr(sess, 'sid', None) or sess.get('_sid')


def check_auth_flow() -> None:
    step('SSO login/callback/me/logout (mocked MSAL)')
    from src.api.app import create_app
    from src.api.extensions import db
    from src.api.models import Organization, User

    tid_a = str(uuid.uuid4())
    tid_b = str(uuid.uuid4())
    oid_1 = str(uuid.uuid4())

    app = create_app()
    client = app.test_client()

    # /me without session
    me0 = client.get('/api/auth/me')
    if me0.status_code != 401:
        fail(f'/me without session expected 401, got {me0.status_code}')
    ok('/me returns 401 when logged out')

    # /login starts flow
    with patch(
        'src.api.auth.msal_client.authorization_url', return_value='https://login.microsoftonline.com/mock/authorize'
    ):
        login = client.get('/api/auth/login?redirect=/connections')
    if login.status_code != 302:
        fail(f'/login expected 302, got {login.status_code}: {login.data}')
    if 'login.microsoftonline.com' not in (login.headers.get('Location') or ''):
        fail(f'/login Location unexpected: {login.headers.get("Location")}')
    ok('/login redirects to Microsoft')

    with client.session_transaction() as sess:
        state = sess.get('oauth_state')
        if not state:
            fail('oauth_state missing from session after /login')
        old_sid = getattr(sess, 'sid', None)

    def _claims(tid: str, oid: str, email: str, name: str):
        return {
            'id_token_claims': {'oid': oid, 'tid': tid, 'email': email, 'name': name},
            'access_token': 'MUST_NOT_BE_STORED',
        }

    # Organizations and members must exist before SSO login.
    with app.app_context():
        for tid, email in ((tid_a, 'alice@acme.test'), (tid_b, 'alice@other.test')):
            org = Organization(name=email.split('@', 1)[1], ms_tenant_id=tid)
            db.session.add(org)
            db.session.flush()
            db.session.add(User(organization_id=org.id, email=email, display_name='Alice', ms_oid=oid_1))
        db.session.commit()

    # First login — org A
    with patch(
        'src.api.auth.msal_client.exchange_auth_code', return_value=_claims(tid_a, oid_1, 'alice@acme.test', 'Alice')
    ):
        cb = client.get(f'/api/auth/callback?code=fake&state={state}')
    if cb.status_code != 302:
        fail(f'/callback expected 302, got {cb.status_code}: {cb.data}')
    loc = cb.headers.get('Location') or ''
    if '/connections' not in loc:
        fail(f'post-login redirect unexpected: {loc}')
    ok(f'/callback redirects to portal ({loc})')

    with client.session_transaction() as sess:
        new_sid = getattr(sess, 'sid', None)
        if not sess.get('user_id') or not sess.get('organization_id'):
            fail('session missing user_id/organization_id after callback')
        if 'access_token' in sess or 'MUST_NOT_BE_STORED' in str(dict(sess)):
            fail('SSO access token must not be stored in session')
        if old_sid and new_sid and old_sid == new_sid:
            fail('session sid did not change after login (fixation)')
        user_id = sess['user_id']
        org_id = sess['organization_id']
    ok('session regenerated; user_id + organization_id set; no SSO token stored')

    me = client.get('/api/auth/me')
    if me.status_code != 200:
        fail(f'/me expected 200, got {me.status_code}: {me.data}')
    body = me.get_json()
    if body.get('email') != 'alice@acme.test':
        fail(f'/me email unexpected: {body}')
    if not body.get('organization') or body['organization'].get('ms_tenant_id') != tid_a:
        fail(f'/me organization unexpected: {body}')
    ok('/me returns user + organization')

    with app.app_context():
        org_count_a = Organization.query.filter_by(ms_tenant_id=tid_a).count()
        user_count = User.query.filter_by(organization_id=org_id, ms_oid=oid_1).count()
        if org_count_a != 1 or user_count != 1:
            fail(f'expected one org A and one user, got orgs={org_count_a} users={user_count}')

    # Same person / same tenant again — reuse user row
    csrf = client.get('/api/auth/csrf-token').get_json()['csrf_token']
    client.post('/api/auth/logout', headers={'X-CSRF-Token': csrf})

    with patch(
        'src.api.auth.msal_client.authorization_url', return_value='https://login.microsoftonline.com/mock/authorize'
    ):
        client.get('/api/auth/login')
    with client.session_transaction() as sess:
        state2 = sess['oauth_state']

    with patch(
        'src.api.auth.msal_client.exchange_auth_code',
        return_value=_claims(tid_a, oid_1, 'alice@acme.test', 'Alice Updated'),
    ):
        client.get(f'/api/auth/callback?code=fake2&state={state2}')

    with app.app_context():
        users = User.query.filter_by(ms_oid=oid_1).all()
        if len(users) != 1:
            fail(f'expected single user row for oid, got {len(users)}')
        if users[0].display_name != 'Alice Updated':
            fail('expected display_name update on re-login')
        orgs = Organization.query.filter_by(ms_tenant_id=tid_a).count()
        if orgs != 1:
            fail(f'expected one org for tid_a, got {orgs}')
    ok('same tenant + oid reuses one user row')

    # Different tenant → different organization
    csrf = client.get('/api/auth/csrf-token').get_json()['csrf_token']
    client.post('/api/auth/logout', headers={'X-CSRF-Token': csrf})
    with patch(
        'src.api.auth.msal_client.authorization_url', return_value='https://login.microsoftonline.com/mock/authorize'
    ):
        client.get('/api/auth/login')
    with client.session_transaction() as sess:
        state3 = sess['oauth_state']
    with patch(
        'src.api.auth.msal_client.exchange_auth_code',
        return_value=_claims(tid_b, oid_1, 'alice@other.test', 'Alice Other'),
    ):
        client.get(f'/api/auth/callback?code=fake3&state={state3}')

    with app.app_context():
        org_b = Organization.query.filter_by(ms_tenant_id=tid_b).one_or_none()
        if org_b is None:
            fail('org for tid_b is missing')
        users_for_oid = User.query.filter_by(ms_oid=oid_1).count()
        if users_for_oid != 2:
            fail(f'expected two user rows (one per org) for same oid, got {users_for_oid}')
    ok('different Entra tenant maps to a different organization')

    # Logout clears session
    csrf = client.get('/api/auth/csrf-token').get_json()['csrf_token']
    out = client.post('/api/auth/logout', headers={'X-CSRF-Token': csrf})
    if out.status_code != 200 or out.get_json().get('status') != 'logged_out':
        fail(f'logout unexpected: {out.status_code} {out.data}')
    me2 = client.get('/api/auth/me')
    if me2.status_code != 401:
        fail(f'/me after logout expected 401, got {me2.status_code}')
    ok('logout clears session')

    # Invalid state
    with patch(
        'src.api.auth.msal_client.authorization_url', return_value='https://login.microsoftonline.com/mock/authorize'
    ):
        client.get('/api/auth/login')
    bad = client.get('/api/auth/callback?code=x&state=wrong')
    if bad.status_code != 400:
        fail(f'bad state expected 400, got {bad.status_code}')
    ok('invalid OAuth state returns 400')

    # Cleanup verification rows (best-effort)
    with app.app_context():
        for tid in (tid_a, tid_b):
            org = Organization.query.filter_by(ms_tenant_id=tid).one_or_none()
            if org:
                User.query.filter_by(organization_id=org.id).delete()
                db.session.delete(org)
        db.session.commit()
    ok(f'cleaned verification orgs (prior user_id={user_id})')


def check_auth_service() -> None:
    """Unit-style checks against complete_sso_login (no HTTP)."""
    step('Auth service layer (injected MSAL exchange)')
    from src.api.app import create_app
    from src.api.auth.service import AuthError, complete_sso_login
    from src.api.extensions import db
    from src.api.models import Organization, User

    tid = str(uuid.uuid4())
    oid = str(uuid.uuid4())
    app = create_app()

    def exchange_ok(_code: str) -> dict:
        return {
            'id_token_claims': {'oid': oid, 'tid': tid, 'email': 'bob@service.test', 'name': 'Bob'},
            'access_token': 'discard-me',
        }

    def exchange_bad_claims(_code: str) -> dict:
        return {'id_token_claims': {'email': 'x@y.z'}}

    with app.app_context():
        try:
            complete_sso_login('x', exchange_auth_code=exchange_bad_claims)
            fail('expected AuthError for missing oid/tid')
        except AuthError as exc:
            if exc.status_code != 401:
                fail(f'missing claims status expected 401, got {exc.status_code}')
        ok('missing oid/tid raises AuthError 401')

        try:
            complete_sso_login('x', tenant_allowlist=['other-tenant'], exchange_auth_code=exchange_ok)
            fail('expected AuthError for allowlist')
        except AuthError as exc:
            if exc.status_code != 403 or exc.error != 'Tenant not allowed':
                fail(f'allowlist error unexpected: {exc.error} {exc.status_code}')
        ok('tenant allowlist raises AuthError 403')

        try:
            complete_sso_login('code0', exchange_auth_code=exchange_ok)
            fail('expected AuthError for an unknown organization')
        except AuthError as exc:
            if exc.reason != 'organization_not_found':
                fail(f'unknown organization error unexpected: {exc.reason}')
        ok('unknown organization is denied')

        seeded = Organization(name='service.test', ms_tenant_id=tid)
        db.session.add(seeded)
        db.session.flush()
        db.session.add(User(organization_id=seeded.id, email='bob@service.test', display_name='Bob', ms_oid=oid))
        db.session.commit()

        first = complete_sso_login('code1', exchange_auth_code=exchange_ok)
        second = complete_sso_login(
            'code2',
            exchange_auth_code=lambda _c: {
                'id_token_claims': {'oid': oid, 'tid': tid, 'email': 'bob@service.test', 'name': 'Bob Two'}
            },
        )
        if first.user_id != second.user_id or first.organization_id != second.organization_id:
            fail('service upsert should reuse same user/org ids')
        user = db.session.get(User, first.user_id)
        if user is None or user.display_name != 'Bob Two':
            fail('service should update display_name on re-login')
        ok('complete_sso_login reuses identity')

        org = Organization.query.filter_by(ms_tenant_id=tid).one_or_none()
        if org:
            User.query.filter_by(organization_id=org.id).delete()
            db.session.delete(org)
            db.session.commit()
        ok('cleaned service-layer verification rows')


def main() -> int:
    print('Portal auth verification (issue #21)')
    failed = 0
    for fn in (check_infra, check_auth_flow, check_auth_service):
        try:
            fn()
        except CheckFailed as exc:
            print(f'  FAIL: {exc}')
            failed += 1
        except Exception as exc:
            print(f'  FAIL: unexpected error: {exc}')
            failed += 1
    print()
    if failed:
        print(f'RESULT: {failed} check(s) failed')
        return 1
    print('RESULT: all checks passed')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
