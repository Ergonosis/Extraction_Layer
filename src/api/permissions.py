"""Permissions for organization and Ergonosis administrators."""

from functools import wraps

from flask import jsonify, session

from src.api.auth.decorators import login_required
from src.api.extensions import db
from src.api.models import User


def can_manage_organization(user: User | None, organization_id: int) -> bool:
    from src.billing.admins import user_is_platform_admin

    if user is None:
        return False
    if user_is_platform_admin(user):
        return True
    return bool(user.is_org_admin and user.organization_id == organization_id)


def organization_admin_required(view):
    """Allow organization admins and platform admins to manage the session organization."""

    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        user = db.session.get(User, session['user_id'])
        if not can_manage_organization(user, int(session['organization_id'])):
            return jsonify({'error': 'Forbidden', 'detail': 'Organization administrator access required.'}), 403
        return view(*args, **kwargs)

    return wrapped
