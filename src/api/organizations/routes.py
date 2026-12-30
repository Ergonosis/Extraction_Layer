"""Organization onboarding and membership routes."""

from collections.abc import Callable
from typing import Any

from flask import Blueprint, jsonify, request, session

from src.api.auth.decorators import session_user
from src.api.organizations import service
from src.api.permissions import organization_admin_required
from src.api.rate_limit import auth_me_limit, mutation_limit
from src.billing.decorators import platform_admin_required

bp = Blueprint('organization_members', __name__)
admin_bp = Blueprint('admin_organizations', __name__)


def _body() -> dict[str, Any]:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise service.MembershipError('INVALID_REQUEST', 'Invalid request body.')
    return body


def _run(action: Callable[[], dict[str, Any]], status: int = 200):
    try:
        return jsonify(action()), status
    except service.MembershipError as exc:
        return jsonify({'error': exc.code, 'detail': exc.message}), exc.status


def _invite(organization_id: int, platform_scope: bool):
    def action():
        body = _body()
        return service.invite_user(
            session_user(),
            organization_id,
            email=body.get('email'),
            role=body.get('role', 'member'),
            platform_scope=platform_scope,
        )

    return _run(action, 201)


def _own_org() -> int:
    return int(session['organization_id'])


@bp.get('/members')
@auth_me_limit
@organization_admin_required
def members():
    return _run(lambda: service.list_members(session_user(), _own_org()))


@bp.post('/invitations')
@mutation_limit
@organization_admin_required
def invite():
    return _invite(_own_org(), False)


@bp.post('/invitations/<int:invitation_id>/resend')
@mutation_limit
@organization_admin_required
def resend(invitation_id: int):
    return _run(lambda: service.resend_invitation(session_user(), _own_org(), invitation_id))


@bp.delete('/invitations/<int:invitation_id>')
@mutation_limit
@organization_admin_required
def revoke(invitation_id: int):
    return _run(lambda: service.revoke_invitation(session_user(), _own_org(), invitation_id))


@bp.delete('/members/<int:user_id>')
@mutation_limit
@organization_admin_required
def remove(user_id: int):
    return _run(lambda: service.remove_user(session_user(), _own_org(), user_id))


@admin_bp.post('')
@mutation_limit
@platform_admin_required
def create_organization():
    def action():
        body = _body()
        return service.create_organization(
            session_user(),
            name=body.get('name'),
            ms_tenant_id=body.get('ms_tenant_id'),
            admin_email=body.get('admin_email'),
        )

    return _run(action, 201)


@admin_bp.get('/<int:organization_id>/members')
@auth_me_limit
@platform_admin_required
def admin_members(organization_id: int):
    return _run(lambda: service.list_members(session_user(), organization_id, platform_scope=True))


@admin_bp.post('/<int:organization_id>/invitations')
@mutation_limit
@platform_admin_required
def admin_invite(organization_id: int):
    return _invite(organization_id, True)


@admin_bp.post('/<int:organization_id>/invitations/<int:invitation_id>/resend')
@mutation_limit
@platform_admin_required
def admin_resend(organization_id: int, invitation_id: int):
    return _run(lambda: service.resend_invitation(session_user(), organization_id, invitation_id, platform_scope=True))


@admin_bp.delete('/<int:organization_id>/invitations/<int:invitation_id>')
@mutation_limit
@platform_admin_required
def admin_revoke(organization_id: int, invitation_id: int):
    return _run(lambda: service.revoke_invitation(session_user(), organization_id, invitation_id, platform_scope=True))


@admin_bp.delete('/<int:organization_id>/members/<int:user_id>')
@mutation_limit
@platform_admin_required
def admin_remove(organization_id: int, user_id: int):
    return _run(lambda: service.remove_user(session_user(), organization_id, user_id, platform_scope=True))
