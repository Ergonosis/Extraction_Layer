"""CRM extraction and organization isolation."""

import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest

from src.api.crm.models import CrmAccount, CrmError
from src.api.crm.wealthbox_client import WealthboxCrmClient
from src.api.crypto import encrypt_token
from src.api.extensions import db
from src.api.models import CrmContactExtract, CrmCredential, CrmPullRun, CrmSettings
from tests.crm_helpers import pull


def _hash(value: str) -> str:
    return hashlib.sha256(value.strip().lower().encode()).hexdigest()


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
    assert pull(crm, 'other').status_code == 200

    response = pull(crm, organization_id=2, user_id=2)
    assert response.status_code == 200
    body = response.get_json()
    assert body['provider'] == 'wealthbox' and body['contact_count'] == 1
    row = db.session.get(CrmContactExtract, (1, 'wealthbox', '1'))
    assert json.loads(row.email_addresses) == [_hash('person@example.com')]
    assert row.primary_phone == _hash('(555) 555-5555')
    assert row.pulled_by_user_id == 1
    assert row.pull_run_id == body['pull_run_id']

    crm.fake.contacts = [crm.fake.contact('2')]
    assert pull(crm).status_code == 200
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

    assert pull(crm).status_code == 200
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
    assert pull(crm, None).status_code == 400
    run = CrmPullRun.query.filter_by(organization_id=3).one()
    assert run.status == 'failed' and run.crm_settings_id is None


def test_missing_token_and_disabled_crm(crm):
    CrmCredential.query.delete()
    db.session.commit()
    assert crm.client.get('/api/crm/status').get_json()[0]['credentials_configured'] is False
    assert pull(crm).status_code == 503

    settings = CrmSettings.query.filter_by(organization_id=1).one()
    settings.status = 'disabled'
    db.session.add(
        CrmCredential(
            crm_settings_id=settings.id, access_token_enc=encrypt_token('test-wealthbox-token'), updated_by_user_id=1
        )
    )
    db.session.commit()
    assert pull(crm).status_code == 400
    db.session.refresh(settings)
    assert settings.status == 'disabled'
    assert crm.fake.calls == 0
    assert [r.status for r in CrmPullRun.query.all()] == ['failed', 'failed']


def test_failed_pulls_preserve_previous_snapshot(crm):
    assert pull(crm).status_code == 200

    crm.fake.error = CrmError('CRM_CREDENTIALS_REJECTED', 'Wealthbox rejected the access token.', 502)
    response = pull(crm)
    assert response.status_code == 502
    settings = CrmSettings.query.filter_by(organization_id=1).one()
    assert settings.status == 'reauth_required'
    assert settings.last_pull_status == 'failed'

    crm.fake.error = None
    crm.fake.account = CrmAccount('99', 'Different account')
    assert pull(crm).status_code == 409

    crm.fake.account = CrmAccount('10', 'Example Wealth')
    crm.fake.contacts = [crm.fake.contact('2')]
    crm.fake.contacts[0].name = None
    response = pull(crm)
    assert response.status_code == 500
    assert 'INSERT' not in response.get_data(as_text=True)

    db.session.expire_all()
    assert [r.contact_id for r in CrmContactExtract.query.filter_by(organization_id=1)] == ['1']
    runs = CrmPullRun.query.order_by(CrmPullRun.id).all()
    assert [r.status for r in runs] == ['succeeded', 'failed', 'failed', 'failed']
    assert settings.status == 'error'


def test_multiple_providers_require_selection(crm):
    _add_other()
    response = pull(crm, None)
    assert response.status_code == 400
    assert response.get_json()['error'] == 'CRM_PROVIDER_REQUIRED'
    assert pull(crm, 'other').status_code == 200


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
    assert pull(crm).status_code == 409
    assert crm.fake.calls == 0

    run.started_at = datetime.now(UTC) - timedelta(minutes=5)
    db.session.commit()
    history = crm.client.get('/api/crm/pulls').get_json()['pulls']
    interrupted = next(r for r in history if r['id'] == run.id)
    assert interrupted['status'] == 'failed'
    assert interrupted['error_code'] == 'CRM_INTERRUPTED'
    assert pull(crm).status_code == 200


def test_crm_endpoints_require_login(crm):
    anonymous = crm.app.test_client()
    assert anonymous.get('/api/crm/status').status_code == 401
    assert anonymous.get('/api/crm/pulls').status_code == 401


def test_factory_registers_wealthbox_and_rejects_unknown():
    from flask import Flask

    from src.api.crm.container import build_crm_service

    app = Flask(__name__)
    with app.app_context():
        service = build_crm_service()
    assert isinstance(service._factory.create('wealthbox', 'token'), WealthboxCrmClient)
    with pytest.raises(CrmError):
        service._factory.create('unknown', 'token')
