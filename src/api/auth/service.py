"""SSO business logic: token exchange, claims, and membership checks (no Flask HTTP)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from src.api.audit import audit
from src.api.auth import msal_client
from src.api.extensions import db
from src.api.models import Organization, User

ExchangeFn = Callable[[str], dict]


class AuthError(Exception):
    """Domain failure from SSO completion; routes map this to HTTP."""

    def __init__(self, error: str, detail: str, *, status_code: int = 401, reason: str | None = None):
        super().__init__(detail)
        self.error = error
        self.detail = detail
        self.status_code = status_code
        self.reason = reason


@dataclass(frozen=True)
class LoginResult:
    user_id: int
    organization_id: int
    session_version: int = 0


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _claims_from_msal_result(result: dict) -> tuple[str, str, str, str]:
    """Return (oid, tid, email, name). Discards access/refresh tokens by design."""
    if 'error' in result or 'id_token_claims' not in result:
        detail = result.get('error_description') or result.get('error') or 'token exchange failed'
        raise AuthError('Authentication failed', str(detail), status_code=401)

    claims = result['id_token_claims']
    oid = claims.get('oid')
    tid = claims.get('tid')
    email = claims.get('email') or claims.get('preferred_username') or ''
    name = claims.get('name') or email or 'User'

    if not oid or not tid:
        raise AuthError('Authentication failed', 'Missing oid or tid in id_token claims', status_code=401)
    return str(oid), str(tid), str(email), str(name)


def _denied(reason: str, detail: str) -> AuthError:
    return AuthError('Access denied', detail, status_code=403, reason=reason)


def _refresh_profile(user: User, email: str, name: str) -> None:
    if email:
        user.email = email
    if name:
        user.display_name = name
    user.last_login = _utcnow()


def _accept_invitation(
    org: Organization | None, token_hash: str, *, oid: str, emails: set[str], email: str, name: str
) -> LoginResult:
    from src.api.organizations.service import find_valid_invitation

    invitation = find_valid_invitation(token_hash)
    if invitation is None:
        raise _denied('invitation_invalid', 'This invitation is invalid or has expired.')
    if org is None or invitation.organization_id != org.id:
        raise _denied('invitation_tenant', 'Sign in with an account from the organization that invited you.')

    org = Organization.query.filter_by(id=org.id).populate_existing().with_for_update().one()
    invitation = find_valid_invitation(token_hash, lock=True)
    if invitation is None:
        raise _denied('invitation_invalid', 'This invitation is invalid or has expired.')
    if invitation.email not in emails:
        raise _denied('invitation_email', 'Sign in with the Microsoft account that received this invitation.')

    user = User.query.filter_by(organization_id=org.id, ms_oid=oid).populate_existing().with_for_update().one_or_none()
    if user is not None and user.is_active:
        raise _denied('already_member', 'This account is already a member of the organization.')
    duplicate = User.query.filter(
        User.organization_id == org.id, User.is_active.is_(True), func.lower(User.email) == invitation.email
    ).first()
    if duplicate is not None:
        raise _denied('already_member', 'This account is already a member of the organization.')

    is_admin = invitation.role == 'org_admin'
    if user is None:
        user = User(
            organization_id=org.id,
            email=email,
            display_name=name,
            ms_oid=oid,
            is_org_admin=is_admin,
            is_active=True,
            session_version=0,
            last_login=_utcnow(),
        )
        db.session.add(user)
        db.session.flush()
    else:
        user.is_active = True
        user.is_org_admin = is_admin
        user.session_version += 1
        _refresh_profile(user, email, name)
    invitation.status = 'accepted'
    invitation.accepted_at = _utcnow()
    db.session.commit()
    audit(
        'organization.invitation.accepted',
        user_id=user.id,
        organization_id=org.id,
        invitation_id=invitation.id,
        role=invitation.role,
    )
    return LoginResult(user_id=user.id, organization_id=org.id, session_version=user.session_version)


def resolve_login(
    *,
    oid: str,
    tid: str,
    email: str,
    name: str,
    invitation_hash: str | None = None,
    alternate_emails: Sequence[str] = (),
) -> LoginResult:
    """Allow only active members of an existing organization or users accepting a valid invitation."""
    try:
        org = Organization.query.filter(func.lower(Organization.ms_tenant_id) == tid.lower()).one_or_none()
        if invitation_hash:
            emails = {value.strip().lower() for value in (email, *alternate_emails) if value and value.strip()}
            return _accept_invitation(org, invitation_hash, oid=oid, emails=emails, email=email, name=name)
        if org is None:
            raise _denied('organization_not_found', 'Your organization has not been set up for Ergonosis Portal.')
        user = User.query.filter_by(organization_id=org.id, ms_oid=oid).populate_existing().one_or_none()
        if user is None or not user.is_active:
            raise _denied('not_invited', 'You need an invitation from your organization admin to sign in.')
        _refresh_profile(user, email, name)
        db.session.commit()
        return LoginResult(user_id=user.id, organization_id=org.id, session_version=user.session_version)
    except AuthError:
        db.session.rollback()
        raise
    except IntegrityError:
        db.session.rollback()
        raise _denied('invitation_invalid', 'This invitation could not be accepted. Try signing in again.') from None


def complete_sso_login(
    code: str,
    *,
    tenant_allowlist: Sequence[str] | None = None,
    exchange_auth_code: ExchangeFn | None = None,
    invitation_hash: str | None = None,
) -> LoginResult:
    """Exchange auth code, enforce allowlist and membership. No session/HTTP."""
    exchange = exchange_auth_code or msal_client.exchange_auth_code
    try:
        result = exchange(code)
    except RuntimeError as exc:
        raise AuthError('Authentication failed', str(exc), status_code=401) from exc

    oid, tid, email, name = _claims_from_msal_result(result or {})

    allowlist = list(tenant_allowlist or [])
    if allowlist and tid not in allowlist:
        raise AuthError(
            'Tenant not allowed',
            'This Microsoft tenant is not permitted to sign in',
            status_code=403,
            reason='tenant_not_allowed',
        )

    preferred = result['id_token_claims'].get('preferred_username')
    return resolve_login(
        oid=oid,
        tid=tid,
        email=email,
        name=name,
        invitation_hash=invitation_hash,
        alternate_emails=(str(preferred),) if preferred else (),
    )
