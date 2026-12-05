"""Security headers and CSRF double-submit validation."""

from __future__ import annotations

import secrets

from flask import Flask, jsonify, request, session

from src.api.csp import DEFAULT_CSP, resolve_csp_mode
from src.env import env_config

MUTATING_METHODS = frozenset({'POST', 'PUT', 'DELETE', 'PATCH'})

# Paths that skip CSRF (Stripe webhook + scheduler job use their own secrets).
CSRF_EXEMPT_PATHS = frozenset({'/api/billing/webhook', '/api/billing/jobs/dunning', '/api/billing/jobs/meter-retry'})


def ensure_csrf_token() -> str:
    """Return the session CSRF token, creating one if missing."""
    token = session.get('csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['csrf_token'] = token
        session.permanent = True
    return token


def register_security_middleware(app: Flask) -> None:
    """Attach CSRF checks and security response headers."""

    @app.before_request
    def _csrf_protect():
        if request.method not in MUTATING_METHODS:
            return None
        if request.path in CSRF_EXEMPT_PATHS:
            return None

        expected = session.get('csrf_token')
        provided = request.headers.get('X-CSRF-Token', '')
        if not expected or not provided or not secrets.compare_digest(expected, provided):
            return jsonify({'error': 'CSRF validation failed'}), 403
        return None

    @app.after_request
    def _security_headers(response):
        if request.path == '/api' or request.path.startswith('/api/'):
            # API responses may contain session, CSRF, or user-specific data.
            response.headers['Cache-Control'] = 'no-store'

        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'

        mode = resolve_csp_mode(app.config.get('CSP_MODE'), flask_env=env_config['FLASK_ENV'])
        policy = (app.config.get('CSP_POLICY') or '').strip() or DEFAULT_CSP
        if mode == 'enforce':
            response.headers['Content-Security-Policy'] = policy
        elif mode == 'report-only':
            response.headers['Content-Security-Policy-Report-Only'] = policy

        return response

    @app.after_request
    def _billing_api_meter(response):
        from src.billing.hooks import maybe_meter_api_request

        maybe_meter_api_request(request, response)
        return response
