"""Organization creation, invitations, and membership management."""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from src.api.audit import audit
from src.api.extensions import db
from src.api.models import Integration, Organization, OrganizationInvitation, PlaidCredential, User
from src.api.organizations.email import send_invitation_email
from src.api.request_origin import get_request_origin
from src.billing.admins import user_is_platform_admin

INVITATION_LIFETIME = timedelta(days=7)
ROLES = ('member', 'org_admin')
_EMAIL = re.compile(r'^[^@\s<>,;"\']+@[^@\s<>,;"\']+\.[^@\s<>,;"\']+$')


class MembershipError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _now() -> datetime:
    return datetime.now(UTC)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _iso(value: datetime | None) -> str | None:
    return _utc(value).isoformat() if value is not None else None


def hash_invitation_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def normalize_email(value: Any) -> str:
    if not isinstance(value, str):
        raise MembershipError('INVALID_EMAIL', 'Enter a valid email address.')
    email = value.strip().lower()
    if len(email) > 320 or not _EMAIL.fullmatch(email) or any(ord(char) < 32 for char in email):
        raise MembershipError('INVALID_EMAIL', 'Enter a valid email address.')
    return email


def _normalize_tenant(value: Any) -> str:
    invalid = MembershipError('INVALID_TENANT', 'Enter a valid Microsoft tenant ID.')
    if not isinstance(value, str):
        raise invalid
    try:
        return str(uuid.UUID(value.strip()))
    except ValueError:
        raise invalid from None


def _normalize_name(value: Any) -> str:
    name = value.strip() if isinstance(value, str) else ''
    if not name or len(name) > 255 or any(ord(char) < 32 for char in name):
        raise MembershipError('INVALID_NAME', 'Enter an organization name.')
    return name


def _lock_org(organization_id: int) -> Organization:
    org = Organization.query.filter_by(id=organization_id).populate_existing().with_for_update().one_or_none()
    if org is None:
        raise MembershipError('ORGANIZATION_NOT_FOUND', 'Organization not found.', 404)
    return org


def _require_manager(actor: User, organization_id: int, platform_scope: bool) -> bool:
    """Authorize the actor and return whether platform-level role management applies."""
    if actor is None or not actor.is_active:
        raise MembershipError('FORBIDDEN', 'Organization administrator access required.', 403)
    platform = user_is_platform_admin(actor)
    if platform_scope:
        if not platform:
            raise MembershipError('FORBIDDEN', 'Platform admin required.', 403)
        return True
    if actor.organization_id == organization_id and (actor.is_org_admin or platform):
        return False
    raise MembershipError('FORBIDDEN', 'Organization administrator access required.', 403)


def _check_role(role: Any, platform: bool) -> str:
    if role not in ROLES:
        raise MembershipError('INVALID_ROLE', 'Choose a valid role.')
    if role == 'org_admin' and not platform:
        raise MembershipError('FORBIDDEN', 'Only Ergonosis admins can manage organization admin invitations.', 403)
    return role


def _expire(organization_id: int) -> None:
    now = _now()
    for invitation in OrganizationInvitation.query.filter_by(organization_id=organization_id, status='pending'):
        if _utc(invitation.expires_at) <= now:
            invitation.status = 'expired'
    db.session.flush()


def _active_member(organization_id: int, email: str) -> User | None:
    return User.query.filter(
        User.organization_id == organization_id, User.is_active.is_(True), func.lower(User.email) == email
    ).first()


def _new_invitation(organization_id: int, email: str, role: str, actor_id: int) -> tuple[OrganizationInvitation, str]:
    token = secrets.token_urlsafe(32)
    now = _now()
    invitation = OrganizationInvitation(
        organization_id=organization_id,
        email=email,
        role=role,
        token_hash=hash_invitation_token(token),
        invited_by_user_id=actor_id,
        status='pending',
        delivery_status='pending',
        created_at=now,
        expires_at=now + INVITATION_LIFETIME,
    )
    db.session.add(invitation)
    db.session.flush()
    return invitation, token


def serialize_invitation(invitation: OrganizationInvitation) -> dict[str, Any]:
    return {
        'id': invitation.id,
        'email': invitation.email,
        'role': invitation.role,
        'status': invitation.status,
        'delivery_status': invitation.delivery_status,
        'created_at': _iso(invitation.created_at),
        'expires_at': _iso(invitation.expires_at),
    }


def serialize_user(user: User) -> dict[str, Any]:
    return {
        'id': user.id,
        'email': user.email,
        'display_name': user.display_name,
        'is_org_admin': bool(user.is_org_admin),
        'last_login': _iso(user.last_login),
    }


def _deliver(invitation: OrganizationInvitation, token: str) -> dict[str, Any]:
    link = f'{get_request_origin()}/invite#token={token}'
    token_hash = invitation.token_hash
    status = send_invitation_email(
        to=invitation.email, organization_name=invitation.organization.name, role=invitation.role, link=link
    )
    db.session.refresh(invitation)
    if invitation.token_hash == token_hash:
        invitation.delivery_status = status
        db.session.commit()
    data = serialize_invitation(invitation)
    if status == 'captured':
        data['dev_invitation_link'] = link
    return data


def create_organization(actor: User, *, name: Any, ms_tenant_id: Any, admin_email: Any) -> dict[str, Any]:
    if actor is None or not actor.is_active or not user_is_platform_admin(actor):
        raise MembershipError('FORBIDDEN', 'Platform admin required.', 403)
    name = _normalize_name(name)
    tenant = _normalize_tenant(ms_tenant_id)
    email = normalize_email(admin_email)
    if Organization.query.filter(func.lower(Organization.ms_tenant_id) == tenant).first() is not None:
        raise MembershipError('TENANT_EXISTS', 'An organization already exists for this Microsoft tenant.', 409)
    try:
        org = Organization(name=name, ms_tenant_id=tenant)
        db.session.add(org)
        db.session.flush()
        invitation, token = _new_invitation(org.id, email, 'org_admin', actor.id)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise MembershipError(
            'TENANT_EXISTS', 'An organization already exists for this Microsoft tenant.', 409
        ) from None
    audit('org.created', user_id=actor.id, organization_id=org.id, ms_tenant_id=tenant)
    audit(
        'organization.invitation.created',
        user_id=actor.id,
        organization_id=org.id,
        invitation_id=invitation.id,
        role='org_admin',
    )
    return {
        'organization': {'organization_id': org.id, 'name': org.name, 'ms_tenant_id': org.ms_tenant_id},
        'invitation': _deliver(invitation, token),
    }


def list_members(actor: User, organization_id: int, *, platform_scope: bool = False) -> dict[str, Any]:
    _require_manager(actor, organization_id, platform_scope)
    if db.session.get(Organization, organization_id) is None:
        raise MembershipError('ORGANIZATION_NOT_FOUND', 'Organization not found.', 404)
    users = (
        User.query.filter_by(organization_id=organization_id, is_active=True).order_by(User.display_name, User.id).all()
    )
    now = _now()
    invitations = (
        OrganizationInvitation.query.filter_by(organization_id=organization_id, status='pending')
        .order_by(OrganizationInvitation.created_at.desc(), OrganizationInvitation.id.desc())
        .all()
    )
    return {
        'users': [serialize_user(user) for user in users],
        'invitations': [serialize_invitation(item) for item in invitations if _utc(item.expires_at) > now],
    }


def invite_user(
    actor: User, organization_id: int, *, email: Any, role: Any = 'member', platform_scope: bool = False
) -> dict[str, Any]:
    platform = _require_manager(actor, organization_id, platform_scope)
    role = _check_role(role, platform)
    email = normalize_email(email)
    try:
        _lock_org(organization_id)
        _expire(organization_id)
        if _active_member(organization_id, email) is not None:
            raise MembershipError('ALREADY_MEMBER', 'This person is already a member of the organization.', 409)
        if OrganizationInvitation.query.filter_by(
            organization_id=organization_id, email=email, status='pending'
        ).first():
            raise MembershipError('INVITATION_EXISTS', 'This person already has a pending invitation.', 409)
        invitation, token = _new_invitation(organization_id, email, role, actor.id)
        db.session.commit()
    except MembershipError:
        db.session.rollback()
        raise
    except IntegrityError:
        db.session.rollback()
        raise MembershipError('INVITATION_EXISTS', 'This person already has a pending invitation.', 409) from None
    audit(
        'organization.invitation.created',
        user_id=actor.id,
        organization_id=organization_id,
        invitation_id=invitation.id,
        role=role,
    )
    return _deliver(invitation, token)


def _pending_invitation(
    actor: User, organization_id: int, invitation_id: int, platform_scope: bool
) -> OrganizationInvitation:
    platform = _require_manager(actor, organization_id, platform_scope)
    _lock_org(organization_id)
    invitation = (
        OrganizationInvitation.query.filter_by(id=invitation_id, organization_id=organization_id)
        .populate_existing()
        .with_for_update()
        .one_or_none()
    )
    if invitation is None:
        raise MembershipError('INVITATION_NOT_FOUND', 'Invitation not found.', 404)
    _check_role(invitation.role, platform)
    if invitation.status != 'pending' or _utc(invitation.expires_at) <= _now():
        raise MembershipError('INVITATION_INACTIVE', 'This invitation is no longer pending.', 409)
    return invitation


def resend_invitation(
    actor: User, organization_id: int, invitation_id: int, *, platform_scope: bool = False
) -> dict[str, Any]:
    try:
        invitation = _pending_invitation(actor, organization_id, invitation_id, platform_scope)
        token = secrets.token_urlsafe(32)
        invitation.token_hash = hash_invitation_token(token)
        invitation.expires_at = _now() + INVITATION_LIFETIME
        invitation.delivery_status = 'pending'
        invitation.invited_by_user_id = actor.id
        db.session.commit()
    except MembershipError:
        db.session.rollback()
        raise
    audit(
        'organization.invitation.resent', user_id=actor.id, organization_id=organization_id, invitation_id=invitation.id
    )
    return _deliver(invitation, token)


def revoke_invitation(
    actor: User, organization_id: int, invitation_id: int, *, platform_scope: bool = False
) -> dict[str, Any]:
    try:
        invitation = _pending_invitation(actor, organization_id, invitation_id, platform_scope)
        invitation.status = 'revoked'
        db.session.commit()
    except MembershipError:
        db.session.rollback()
        raise
    audit(
        'organization.invitation.revoked',
        user_id=actor.id,
        organization_id=organization_id,
        invitation_id=invitation.id,
    )
    return serialize_invitation(invitation)


def remove_user(actor: User, organization_id: int, user_id: int, *, platform_scope: bool = False) -> dict[str, Any]:
    from src.api.plaid_bp import secret_store

    platform = _require_manager(actor, organization_id, platform_scope)
    unsynced: list[int] = []
    try:
        _lock_org(organization_id)
        user = (
            User.query.filter_by(id=user_id, organization_id=organization_id, is_active=True)
            .populate_existing()
            .with_for_update()
            .one_or_none()
        )
        if user is None:
            raise MembershipError('USER_NOT_FOUND', 'User not found in this organization.', 404)
        if user.id == actor.id:
            raise MembershipError('CANNOT_REMOVE_SELF', 'You cannot remove yourself.', 400)
        if not platform and (user.is_org_admin or user_is_platform_admin(user)):
            raise MembershipError('FORBIDDEN', 'Organization admins can only remove regular users.', 403)

        now = _now()
        user.is_active = False
        user.is_org_admin = False
        user.session_version += 1
        for integration in Integration.query.filter_by(user_id=user.id, organization_id=organization_id).all():
            for cred in list(integration.plaid_credentials):
                if secret_store.lock_card(cred.id) is None:
                    continue
                try:
                    secret_store.delete_card_token(organization_id, cred.card_id)
                except secret_store.SecretStoreError as exc:
                    raise MembershipError(
                        'PLAID_CLEANUP_FAILED', "Could not remove this user's Plaid cards. Please try again.", 503
                    ) from exc
                unsynced.append(cred.id)
                db.session.delete(cred)
            if integration.ms_graph_credential is not None:
                db.session.delete(integration.ms_graph_credential)
            for permission in list(integration.ms_graph_permissions or []):
                db.session.delete(permission)
            integration.status = 'not_connected'
            integration.connected_account = None
            integration.connected_at = None
            integration.updated_at = now
        db.session.commit()
    except MembershipError:
        db.session.rollback()
        if unsynced:
            # These secrets are already gone; mark the cards so the next sync restores them.
            PlaidCredential.query.filter(PlaidCredential.id.in_(unsynced)).update(
                {'pipeline_synced_at': None}, synchronize_session=False
            )
            db.session.commit()
        raise
    audit('organization.user.removed', user_id=actor.id, organization_id=organization_id, target_user_id=user_id)
    return {'id': user_id, 'removed': True}


def find_valid_invitation(token_hash: str, *, lock: bool = False) -> OrganizationInvitation | None:
    query = OrganizationInvitation.query.filter_by(token_hash=token_hash).populate_existing()
    if lock:
        query = query.with_for_update()
    invitation = query.one_or_none()
    if invitation is None or invitation.status != 'pending' or _utc(invitation.expires_at) <= _now():
        return None
    return invitation
