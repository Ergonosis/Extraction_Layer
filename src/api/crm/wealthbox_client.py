import logging
import math
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import requests

from src.api.crm.models import CanonicalCrmContact, CrmAccount, CrmError

logger = logging.getLogger(__name__)

BASE_URL = 'https://api.crmworkspace.com/v1'
PER_PAGE = 100
MAX_RETRIES = 3
# Leave time before the 60-second Cloud Run limit to save the result.
PULL_TIME_LIMIT = 50.0


def _text(value: Any) -> str | None:
    if value is None:
        return None
    result = str(value).strip()
    return result or None


def _spending(value: Any) -> float | None:
    if value is None or value == '':
        return None
    try:
        result = float(value)
    except TypeError, ValueError:
        return None
    return result if math.isfinite(result) else None


def _list(row: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = row.get(key) or []
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError('Invalid list')
    return value


def map_contact(row: dict[str, Any]) -> CanonicalCrmContact | None:
    kind = row.get('type')
    if kind not in ('Person', 'Organization'):
        return None
    contact_id = _text(row.get('id'))
    first = _text(row.get('first_name'))
    last = _text(row.get('last_name'))
    name = ' '.join(part for part in (first, last) if part) or _text(row.get('name'))
    if not contact_id or not name:
        return None

    emails: list[str] = []
    seen: set[str] = set()
    for item in _list(row, 'email_addresses'):
        email = _text(item.get('address'))
        if email and email.lower() not in seen:
            seen.add(email.lower())
            emails.append(email)

    phones = [p for p in _list(row, 'phone_numbers') if _text(p.get('address'))]
    principal = next((p for p in phones if p.get('principal') is True), None)
    chosen = principal or (phones[0] if phones else None)

    household = row.get('household') or {}
    if not isinstance(household, dict):
        raise TypeError('Invalid household')

    spending = next((f.get('value') for f in _list(row, 'custom_fields') if f.get('name') == 'Spending'), None)
    client_since = _text(row.get('client_since'))
    if client_since:
        try:
            client_since = datetime.fromisoformat(client_since[:10]).date().isoformat()
        except ValueError:
            client_since = None

    return CanonicalCrmContact(
        contact_id=contact_id,
        name=name,
        first_name=first,
        last_name=last,
        contact_type='Company' if kind == 'Organization' else 'Person',
        tags=[tag for item in _list(row, 'tags') if (tag := _text(item.get('name')))],
        email_addresses=emails,
        primary_phone=_text(chosen.get('address')) if chosen else None,
        household_name=_text(household.get('name')),
        household_id=_text(household.get('id')),
        household_role=_text(household.get('title')),
        assigned_to=_text(row.get('assigned_to')),
        client_since=client_since,
        spending=_spending(spending),
        source='wealthbox_api',
        raw_file_ref='wealthbox://contacts',
    )


class WealthboxCrmClient:
    provider_name = 'wealthbox'

    def __init__(
        self,
        token: str,
        *,
        http: requests.Session | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._token = token
        self._http = http or requests.Session()
        self._clock = clock
        self._sleep = sleep
        self._deadline = clock() + PULL_TIME_LIMIT
        self._last_request: float | None = None

    def _timeout(self) -> CrmError:
        return CrmError(
            'CRM_TIMEOUT', 'The CRM pull took too long to finish. Previously saved contacts were kept.', 504
        )

    def _wait(self, seconds: float) -> None:
        if self._clock() + seconds >= self._deadline:
            raise self._timeout()
        if seconds > 0:
            self._sleep(seconds)

    def _retry_delay(self, response: requests.Response, attempt: int) -> float:
        raw = response.headers.get('Retry-After')
        if raw:
            try:
                delay = float(raw)
                if math.isfinite(delay):
                    return max(1.0, delay)
            except ValueError:
                try:
                    return max(1.0, (parsedate_to_datetime(raw) - datetime.now(UTC)).total_seconds())
                except TypeError, ValueError:
                    pass
        return float(2**attempt)

    def _get(self, path: str, params: dict[str, int] | None = None) -> dict[str, Any]:
        for attempt in range(MAX_RETRIES + 1):
            delay = 0.0
            if self._last_request is not None:
                delay = max(0.0, 1.0 - (self._clock() - self._last_request))
            self._wait(delay)
            remaining = self._deadline - self._clock()
            self._last_request = self._clock()
            try:
                response = self._http.get(
                    f'{BASE_URL}{path}',
                    params=params,
                    headers={'ACCESS_TOKEN': self._token, 'Accept': 'application/json'},
                    timeout=min(10.0, remaining),
                    allow_redirects=False,
                )
            except requests.Timeout:
                raise self._timeout() from None
            except requests.RequestException:
                raise CrmError('CRM_UNAVAILABLE', 'Could not reach Wealthbox. Try again later.') from None

            status = response.status_code
            logger.info('CRM request provider=wealthbox status=%s', status)
            if status == 429:
                if attempt >= MAX_RETRIES:
                    raise CrmError('CRM_RATE_LIMITED', 'Wealthbox is limiting requests. Try again later.', 503)
                self._wait(self._retry_delay(response, attempt))
                continue
            if status in (401, 403):
                raise CrmError('CRM_CREDENTIALS_REJECTED', 'Wealthbox rejected the access token or its permissions.')
            if status != 200:
                raise CrmError('CRM_UNAVAILABLE', f'Wealthbox returned an error (HTTP {status}). Try again later.')
            try:
                data = response.json()
            except ValueError:
                raise CrmError('CRM_INVALID_RESPONSE', 'Wealthbox returned an invalid response.') from None
            if not isinstance(data, dict):
                raise CrmError('CRM_INVALID_RESPONSE', 'Wealthbox returned an invalid response.')
            return data
        raise CrmError('CRM_RATE_LIMITED', 'Wealthbox is limiting requests. Try again later.', 503)

    def fetch_account(self) -> CrmAccount:
        data = self._get('/me')
        current = data.get('current_user')
        if not isinstance(current, dict) or _text(current.get('account')) is None:
            raise CrmError('CRM_INVALID_RESPONSE', 'Wealthbox returned an invalid account response.')
        account_id = str(current['account'])
        accounts = data.get('accounts') or []
        name = None
        if isinstance(accounts, list):
            for account in accounts:
                if isinstance(account, dict) and str(account.get('id')) == account_id:
                    name = _text(account.get('name'))
                    break
        return CrmAccount(account_id=account_id, account_name=name)

    def check_contacts_access(self) -> None:
        data = self._get('/contacts', {'page': 1, 'per_page': 1})
        if not isinstance(data.get('contacts'), list):
            raise CrmError('CRM_INVALID_RESPONSE', 'Wealthbox returned an invalid contacts response.')

    def fetch_contacts(self) -> list[CanonicalCrmContact]:
        contacts: dict[str, CanonicalCrmContact] = {}
        page = 1
        while True:
            data = self._get('/contacts', {'page': page, 'per_page': PER_PAGE})
            rows = data.get('contacts')
            if not isinstance(rows, list):
                raise CrmError('CRM_INVALID_RESPONSE', 'Wealthbox returned an invalid contacts response.')
            try:
                for row in rows:
                    if not isinstance(row, dict):
                        raise TypeError('Invalid contact')
                    contact = map_contact(row)
                    if contact is not None:
                        contacts[contact.contact_id] = contact
            except TypeError, ValueError:
                raise CrmError('CRM_INVALID_RESPONSE', 'Wealthbox returned an invalid contacts response.') from None
            if self._clock() >= self._deadline:
                raise self._timeout()
            if len(rows) < PER_PAGE:
                return list(contacts.values())
            page += 1
