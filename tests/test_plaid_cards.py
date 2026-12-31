"""Multiple Plaid cards per user and their Secret Manager sync."""

import base64
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from plaid.exceptions import ApiException

from src.api import pipeline
from src.api.crypto import decrypt_token
from src.api.extensions import db
from src.api.models import PlaidCredential, User
from src.api.plaid_bp import secret_store, service
from src.billing import hooks as billing_hooks
from src.env import env_config
from tests.organization_helpers import CSRF


def _resp(data):
    return SimpleNamespace(to_dict=lambda: data)


def _plaid_error(code):
    exc = ApiException(status=400, reason='Bad Request')
    exc.body = json.dumps({'error_code': code})
    return exc


class FakePlaid:
    def __init__(self):
        self.items = {}
        self.removed = []
        self.link_requests = []

    def add(self, key, inst='ins_1', mask='1111'):
        self.items[f'access-{key}'] = {'key': key, 'inst': inst, 'mask': mask, 'error': None}
        return f'public-{key}'

    def link_token_create(self, req):
        self.link_requests.append(req.to_dict())
        return _resp({'link_token': 'link-1', 'expiration': None})

    def item_public_token_exchange(self, req):
        key = req.public_token.removeprefix('public-')
        if f'access-{key}' not in self.items:
            raise _plaid_error('INVALID_PUBLIC_TOKEN')
        return {'access_token': f'access-{key}', 'item_id': f'item-{key}'}

    def item_get(self, req):
        item = self.items[req.access_token]
        if item['error'] == 'BOOM':
            raise _plaid_error('BOOM')
        error = {'error_code': item['error']} if item['error'] else None
        return _resp({'item': {'institution_id': item['inst'], 'error': error}})

    def institutions_get_by_id(self, req):
        return _resp({'institution': {'name': f'Bank {req.institution_id}'}})

    def accounts_get(self, req):
        return _resp({'accounts': [{'name': 'Checking', 'mask': self.items[req.access_token]['mask']}]})

    def item_remove(self, req):
        self.removed.append(req.access_token)


class FakeSecretManager:
    def __init__(self):
        self.secrets = {}
        self.fail_write = False
        self.fail_delete = set()

    def post(self, url, params=None, json=None, timeout=None):
        if self.fail_write:
            return SimpleNamespace(status_code=403)
        if params:
            name = params['secretId']
            if name in self.secrets:
                return SimpleNamespace(status_code=409)
            self.secrets[name] = {'labels': json['labels'], 'value': None}
            return SimpleNamespace(status_code=200)
        name = url.rsplit('/', 1)[1].removesuffix(':addVersion')
        self.secrets[name]['value'] = base64.b64decode(json['payload']['data']).decode()
        return SimpleNamespace(status_code=200)

    def delete(self, url, timeout=None):
        name = url.rsplit('/', 1)[1]
        if name in self.fail_delete:
            return SimpleNamespace(status_code=500)
        return SimpleNamespace(status_code=200 if self.secrets.pop(name, None) else 404)


@pytest.fixture
def plaid(portal, monkeypatch):
    fake = FakePlaid()
    monkeypatch.setattr(service, 'get_plaid_client', lambda: fake)
    monkeypatch.setattr(billing_hooks, 'require_commercial_access', MagicMock())
    monkeypatch.setattr(billing_hooks, 'record_export_usage', MagicMock())
    monkeypatch.setenv('PLAID_SECRET_SYNC_ENABLED', 'false')
    return fake


@pytest.fixture
def vault(plaid, monkeypatch):
    fake = FakeSecretManager()

    @contextmanager
    def client():
        yield fake

    monkeypatch.setattr(secret_store, '_client', client)
    monkeypatch.setenv('PLAID_SECRET_SYNC_ENABLED', 'true')
    return fake


def post(client, action, **body):
    return client.post(f'/api/plaid/{action}', json=body, headers=CSRF)


def link(client, plaid, key, **kwargs):
    resp = post(client, 'exchange', public_token=plaid.add(key, **kwargs))
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()['card_id']


def name(card_id, org=1):
    return f'PLAID_CARD_TOKEN__ORG_{org}__CARD_{card_id}'


def test_link_and_manage_several_cards(portal, plaid, monkeypatch):
    client = portal.client_for(3)
    assert post(client, 'connect').get_json()['integration']['status'] == 'connecting'
    first = link(client, plaid, 'a')
    second = link(client, plaid, 'b', inst='ins_2')
    assert first != second and secret_store.is_valid_card_id(first)

    # Starting, cancelling, or failing another link leaves cards alone.
    assert post(client, 'connect').get_json()['integration']['status'] == 'connected'
    assert post(client, 'exchange', public_token='public-missing').status_code == 502
    integration = post(client, 'cancel').get_json()['integration']
    assert integration['status'] == 'connected'
    assert [c['card_id'] for c in integration['cards']] == [first, second]
    assert integration['cards'][0]['account_summary'] == 'Checking ••1111'
    assert 'access' not in json.dumps(integration)

    listed = client.get('/api/integrations/').get_json()['integrations']
    assert all(('cards' in row) == (row['provider'] == 'plaid') for row in listed)

    assert post(client, 'disconnect').status_code == 400
    assert post(client, 'export').status_code == 400
    assert post(client, 'disconnect', card_id='nope').status_code == 400

    tokens = []

    def fetch(_client, token, **kwargs):
        tokens.append(token)
        path = Path(kwargs['output_dir']) / 'out.json'
        path.write_text('{"transactions": []}')
        return str(path)

    monkeypatch.setattr(service, 'fetch_and_store', fetch)
    assert post(client, 'export', card_id=second).get_json()['item_id'] == 'item-b'
    assert tokens == ['access-b']

    left = post(client, 'disconnect', card_id=first).get_json()['integration']
    assert [c['card_id'] for c in left['cards']] == [second] and plaid.removed == ['access-a']
    assert post(client, 'disconnect').get_json()['integration']['status'] == 'not_connected'


def test_duplicate_accounts_are_rejected_within_an_org(portal, plaid):
    link(portal.client_for(3), plaid, 'a')
    resp = post(portal.client_for(2), 'exchange', public_token=plaid.add('b'))
    assert resp.status_code == 409 and plaid.removed == ['access-b']
    link(portal.client_for(3), plaid, 'c', mask='2222')
    link(portal.client_for(4), plaid, 'd')


def test_other_users_cannot_touch_a_card(portal, plaid):
    card = link(portal.client_for(3), plaid, 'a')
    for other in (2, 4):
        client = portal.client_for(other)
        for action in ('connect', 'disconnect', 'export'):
            assert post(client, action, card_id=card).status_code == 404
    assert PlaidCredential.query.count() == 1 and not plaid.removed


def test_status_and_reconnect_per_card(portal, plaid):
    client = portal.client_for(3)
    first = link(client, plaid, 'a')
    link(client, plaid, 'b', inst='ins_2')
    plaid.items['access-a']['error'] = 'ITEM_LOGIN_REQUIRED'
    integration = client.get('/api/plaid/status').get_json()['integration']
    assert integration['status'] == 'connected'
    assert [c['status'] for c in integration['cards']] == ['reauth_required', 'connected']

    plaid.items['access-b']['error'] = 'BOOM'
    assert client.get('/api/plaid/status').get_json()['integration']['status'] == 'reauth_required'

    assert post(client, 'connect', card_id=first).status_code == 200
    request = plaid.link_requests[-1]
    assert request['access_token'] == 'access-a' and 'products' not in request

    plaid.items['access-a']['error'] = None
    cred = PlaidCredential.query.filter_by(card_id=first).one()
    cred.institution_id = cred.account_summary = None
    db.session.commit()
    card = client.get('/api/plaid/status').get_json()['integration']['cards'][0]
    assert card['card_id'] == first and card['status'] == 'connected' and card['account_summary']
    assert decrypt_token(PlaidCredential.query.filter_by(card_id=first).one().access_token_enc) == 'access-a'


def test_sync_defaults_to_prod_only(monkeypatch):
    monkeypatch.delenv('PLAID_SECRET_SYNC_ENABLED', raising=False)
    for env, expected in (('dev', False), ('staging', False), ('prod', True)):
        monkeypatch.setitem(env_config, 'APP_ENV', env)
        assert secret_store.sync_enabled() is expected
    monkeypatch.setenv('PLAID_SECRET_SYNC_ENABLED', 'false')
    assert not secret_store.sync_enabled()


def test_secret_written_on_link_and_deleted_on_disconnect(portal, plaid, vault):
    client = portal.client_for(3)
    card = link(client, plaid, 'a')
    assert vault.secrets == {name(card): {'labels': {'kind': 'plaid-card-token', 'org_id': '1'}, 'value': 'access-a'}}
    assert PlaidCredential.query.one().pipeline_synced_at is not None

    vault.fail_delete.add(name(card))
    assert post(client, 'disconnect', card_id=card).status_code == 503
    assert PlaidCredential.query.count() == 1 and not plaid.removed

    vault.fail_delete.clear()
    assert post(client, 'disconnect', card_id=card).status_code == 200
    assert not vault.secrets

    other = link(client, plaid, 'b')
    vault.secrets.clear()  # already gone
    assert post(client, 'disconnect', card_id=other).status_code == 200


def test_failed_sync_is_retried(portal, plaid, vault, monkeypatch):
    monkeypatch.setattr(pipeline, '_trigger_job', lambda *_: ({'execution_id': 'x'}, 202))
    client = portal.client_for(3)
    vault.fail_write = True
    first = link(client, plaid, 'a')
    assert PlaidCredential.query.one().pipeline_synced_at is None

    vault.fail_write = False
    vault.secrets[name(first)] = {'labels': {}, 'value': None}  # interrupted earlier attempt
    client.get('/api/plaid/status')
    assert vault.secrets[name(first)]['value'] == 'access-a'

    vault.fail_write = True
    second = link(client, plaid, 'b', inst='ins_2')
    foreign = link(portal.client_for(4), plaid, 'c')
    vault.fail_write = False
    teammate = portal.client_for(2)
    assert teammate.post('/api/pipeline_run/auditing', headers=CSRF).status_code == 202
    assert name(second) not in vault.secrets
    assert teammate.post('/api/pipeline_run/unification', headers=CSRF).status_code == 202
    assert name(second) in vault.secrets and name(foreign, 2) not in vault.secrets


def test_removing_user_deletes_card_secrets(portal, plaid, vault):
    member, admin = portal.client_for(3), portal.client_for(2)
    first = link(member, plaid, 'a')
    second = link(member, plaid, 'b', inst='ins_2')

    vault.fail_delete.add(name(second))
    assert admin.delete('/api/organization/members/3', headers=CSRF).status_code == 503
    db.session.expire_all()
    assert db.session.get(User, 3).is_active
    assert PlaidCredential.query.filter_by(card_id=first).one().pipeline_synced_at is None

    vault.fail_delete.clear()
    assert admin.delete('/api/organization/members/3', headers=CSRF).status_code == 200
    assert not vault.secrets and PlaidCredential.query.count() == 0


def test_transport_errors_hide_details(monkeypatch):
    def boom(**_):
        raise OSError('access-production-leak')

    monkeypatch.setattr('google.auth.default', boom)
    with pytest.raises(secret_store.SecretStoreError) as error:
        secret_store.write_card_token(1, 'a' * 32, 'access-production-leak')
    assert 'leak' not in str(error.value)
