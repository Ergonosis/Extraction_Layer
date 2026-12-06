"""Portal access gate based on billing health and commercial setup."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.api.extensions import db
from src.billing.admins import user_is_platform_admin
from src.billing.models import OrganizationBilling

if TYPE_CHECKING:
    from src.api.models import User

_USER_MESSAGES = {
    'invalid_organization': 'Billing access denied for this organization',
    'suspended': 'Billing access suspended for this organization',
    'missing_plan': 'Payment plan has not been set up',
    'missing_payment_method': 'Payment method has not been set up',
    'missing_plan_and_payment_method': 'Payment plan and payment method have not been set up',
}


class EntitlementError(Exception):
    """Raised when an org is not allowed to use paid Portal features."""

    def __init__(self, organization_id: int, reason: str = 'suspended') -> None:
        self.organization_id = organization_id
        self.reason = reason
        super().__init__(f'organization {organization_id} entitlement: {reason}')

    @property
    def user_message(self) -> str:
        return _USER_MESSAGES.get(self.reason, 'Billing access denied for this organization')


def assert_org_entitled(organization_id: int) -> None:
    """Raise EntitlementError if the org must not use paid actions.

    No billing row yet → treated as entitled (setup not finished).
    Row with entitlement=suspended → blocked.
    """
    if organization_id <= 0:
        raise EntitlementError(organization_id, reason='invalid_organization')

    row = (
        db.session.execute(db.select(OrganizationBilling).where(OrganizationBilling.organization_id == organization_id))
        .scalars()
        .one_or_none()
    )
    if row is None:
        return
    if row.entitlement == 'suspended':
        raise EntitlementError(organization_id, reason='suspended')
    return


def _plan_configured(row: OrganizationBilling) -> bool:
    return bool(row.flat_enabled or row.exports_enabled or row.api_calls_enabled)


def _payment_method_on_file(row: OrganizationBilling) -> bool:
    return bool(row.default_payment_method_id or row.pm_last4)


def assert_commercial_access(organization_id: int, *, user: User | None = None) -> None:
    """Raise EntitlementError unless the org may use Connect / Extract / Upload.

    Platform-admin acting users bypass. Suspended entitlement always blocks.
    Free Account orgs skip plan + payment-method checks. Otherwise both a
    configured plan (any meter enabled) and a payment method are required.
    """
    if organization_id <= 0:
        raise EntitlementError(organization_id, reason='invalid_organization')

    if user is not None and user_is_platform_admin(user):
        return

    row = (
        db.session.execute(db.select(OrganizationBilling).where(OrganizationBilling.organization_id == organization_id))
        .scalars()
        .one_or_none()
    )
    if row is not None and row.entitlement == 'suspended':
        raise EntitlementError(organization_id, reason='suspended')

    if row is not None and row.free_account:
        return

    has_plan = bool(row and _plan_configured(row))
    has_pm = bool(row and _payment_method_on_file(row))
    if has_plan and has_pm:
        return
    if not has_plan and not has_pm:
        raise EntitlementError(organization_id, reason='missing_plan_and_payment_method')
    if not has_plan:
        raise EntitlementError(organization_id, reason='missing_plan')
    raise EntitlementError(organization_id, reason='missing_payment_method')
