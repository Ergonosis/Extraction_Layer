from flask import Blueprint, jsonify, request, session

from src.api.audit import audit
from src.api.auth.decorators import login_required
from src.api.crm.container import build_crm_credential_service, build_crm_factory, build_crm_service
from src.api.crm.models import CrmError
from src.api.crm_bp import bp
from src.api.extensions import db
from src.api.models import Organization, User
from src.api.permissions import can_manage_organization, organization_admin_required
from src.api.rate_limit import mutation_limit
from src.billing.decorators import platform_admin_required

admin_bp = Blueprint('admin_crm', __name__)


def _save(organization_id: int, provider: str):
    from src.billing.entitlement import EntitlementError
    from src.billing.hooks import require_commercial_access

    user_id = int(session['user_id'])
    try:
        require_commercial_access(organization_id, user_id=user_id)
    except EntitlementError as exc:
        return jsonify({'error': exc.error_name, 'detail': exc.user_message}), 403

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({'error': 'Invalid request body.'}), 400
    try:
        result = build_crm_credential_service().save(organization_id, user_id, provider, body.get('access_token'))
        return jsonify(result)
    except CrmError as exc:
        return jsonify({'error': exc.code, 'detail': exc.message}), exc.status


def _remove(organization_id: int, provider: str):
    try:
        return jsonify(build_crm_credential_service().remove(organization_id, int(session['user_id']), provider))
    except CrmError as exc:
        return jsonify({'error': exc.code, 'detail': exc.message}), exc.status


def _overview(organization_id: int):
    from flask import current_app

    builder = current_app.extensions.get('crm_service_builder', build_crm_service)
    return jsonify({'connections': builder().status(organization_id), 'providers': build_crm_factory().providers()})


@bp.get('/permissions')
@login_required
def permissions():
    user = db.session.get(User, session['user_id'])
    return jsonify({'can_manage': can_manage_organization(user, int(session['organization_id']))})


@bp.get('/setup')
@organization_admin_required
def setup():
    return _overview(int(session['organization_id']))


@bp.put('/<provider>/credentials')
@mutation_limit
@organization_admin_required
def save_credentials(provider: str):
    return _save(int(session['organization_id']), provider)


@bp.delete('/<provider>/credentials')
@mutation_limit
@organization_admin_required
def remove_credentials(provider: str):
    return _remove(int(session['organization_id']), provider)


def _missing(organization_id: int):
    if db.session.get(Organization, organization_id) is None:
        return jsonify({'error': 'Organization not found.'}), 404
    return None


@admin_bp.get('/orgs')
@platform_admin_required
def list_orgs():
    orgs = Organization.query.order_by(Organization.name, Organization.id).all()
    return jsonify({'organizations': [{'organization_id': org.id, 'name': org.name} for org in orgs]})


@admin_bp.get('/orgs/<int:organization_id>')
@platform_admin_required
def admin_setup(organization_id: int):
    return _missing(organization_id) or _overview(organization_id)


@admin_bp.put('/orgs/<int:organization_id>/<provider>/credentials')
@mutation_limit
@platform_admin_required
def admin_save(organization_id: int, provider: str):
    return _missing(organization_id) or _save(organization_id, provider)


@admin_bp.delete('/orgs/<int:organization_id>/<provider>/credentials')
@mutation_limit
@platform_admin_required
def admin_remove(organization_id: int, provider: str):
    return _missing(organization_id) or _remove(organization_id, provider)


def _user_data(user: User):
    return {
        'id': user.id,
        'email': user.email,
        'display_name': user.display_name,
        'is_org_admin': bool(user.is_org_admin),
    }


@admin_bp.get('/orgs/<int:organization_id>/users')
@platform_admin_required
def list_users(organization_id: int):
    missing = _missing(organization_id)
    if missing:
        return missing
    users = (
        User.query.filter_by(organization_id=organization_id, is_active=True).order_by(User.display_name, User.id).all()
    )
    return jsonify({'users': [_user_data(user) for user in users]})


@admin_bp.put('/orgs/<int:organization_id>/users/<int:user_id>/admin')
@mutation_limit
@platform_admin_required
def set_org_admin(organization_id: int, user_id: int):
    missing = _missing(organization_id)
    if missing:
        return missing
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get('is_org_admin'), bool):
        return jsonify({'error': 'Invalid request body.'}), 400
    user = User.query.filter_by(id=user_id, organization_id=organization_id, is_active=True).one_or_none()
    if user is None:
        return jsonify({'error': 'User not found in this organization.'}), 404
    user.is_org_admin = body['is_org_admin']
    db.session.commit()
    audit(
        'organization.admin.changed',
        user_id=int(session['user_id']),
        organization_id=organization_id,
        target_user_id=user_id,
        is_org_admin=bool(user.is_org_admin),
    )
    return jsonify(_user_data(user))
