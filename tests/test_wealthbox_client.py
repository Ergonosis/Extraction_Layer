"""Wealthbox API client mapping, pagination, retries, and token verification."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.api.crm.models import CanonicalCrmContact, CrmAccount, CrmError
from src.api.crm.wealthbox_client import WealthboxCrmClient
from src.api.crm.wealthbox_provider import WealthboxProviderFactory, WealthboxTokenVerifier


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


def test_wealthbox_verifier_checks_account_and_contacts_access():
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
