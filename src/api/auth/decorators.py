"""Auth decorators for protected portal routes."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps

from flask import Response, jsonify, session

from src.api.auth.session_utils import destroy_session
from src.api.extensions import db
from src.api.models import User


def session_user() -> User | None:
    """Return the signed-in user only while that user and session remain valid."""
    user_id = session.get('user_id')
    organization_id = session.get('organization_id')
    if not user_id or not organization_id:
        return None
    user = db.session.get(User, user_id)
    if user is None or user.organization_id != organization_id:
        return None
    if not user.is_active or session.get('session_version', 0) != user.session_version:
        return None
    return user


def login_required[**P, R](view: Callable[P, R]) -> Callable[P, R | tuple[Response, int]]:
    """Require session user_id + organization_id that match a real user row."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        user_id = session.get('user_id')
        organization_id = session.get('organization_id')
        if not user_id or not organization_id:
            return jsonify({'error': 'Authentication required'}), 401

        if session_user() is None:
            destroy_session()
            return jsonify({'error': 'Authentication required'}), 401

        return view(*args, **kwargs)

    return wrapped
