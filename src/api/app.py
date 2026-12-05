"""Flask application factory for the portal API."""

import logging
import os
import sys

import structlog
from flask import Flask, jsonify, request, send_from_directory, session
from flask_cors import CORS
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException

from src.api.config import Config
from src.api.extensions import db, migrate
from src.api.json_provider import MsgspecProvider
from src.api.middleware import register_security_middleware
from src.api.rate_limit import init_limiter, limiter
from src.env import load_env

load_env()
logger = logging.getLogger(__name__)
_DEV_SECRET_DEFAULT = 'dev-only-change-me'


def _assert_dev_login_safe(app: Flask) -> None:
    """Refuse to boot if ENABLE_DEV_LOGIN is on in production."""
    enabled = bool(app.config.get('ENABLE_DEV_LOGIN'))
    env = (app.config.get('FLASK_ENV') or '').strip().lower()
    if enabled and env == 'production':
        logger.critical(
            'REFUSING TO START: ENABLE_DEV_LOGIN=true while FLASK_ENV=production. '
            'Disable ENABLE_DEV_LOGIN before deploying.'
        )
        raise RuntimeError('ENABLE_DEV_LOGIN cannot be enabled when FLASK_ENV=production')
    if enabled:
        # Loud startup warning for local/dev
        banner = (
            '\n'
            '!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n'
            '!!  WARNING: ENABLE_DEV_LOGIN is ON                       !!\n'
            '!!  POST /api/auth/dev-login bypasses Microsoft SSO.      !!\n'
            '!!  NEVER enable this setting in production.              !!\n'
            '!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n'
        )
        print(banner, file=sys.stderr)
        logger.warning('ENABLE_DEV_LOGIN is enabled (FLASK_ENV=%s) — local SSO bypass active', env or 'development')


def _assert_production_secrets(app: Flask) -> None:
    """Refuse weak / missing secrets when FLASK_ENV=production (issue #28)."""
    env = (app.config.get('FLASK_ENV') or '').strip().lower()
    if env != 'production':
        return

    secret = app.config.get('SECRET_KEY') or ''
    fernet = app.config.get('EXTRACTION_PORTAL_FERNET_KEY') or ''
    use_gcp = bool(app.config.get('USE_GCP_SECRETS'))

    problems: list[str] = []
    if not secret or secret == _DEV_SECRET_DEFAULT:
        problems.append('SECRET_KEY must be set to a non-default value')
    if not fernet:
        problems.append('EXTRACTION_PORTAL_FERNET_KEY must be set')
    if not use_gcp:
        problems.append('USE_GCP_SECRETS must be true in production')
    if not app.config.get('SESSION_COOKIE_SECURE', False):
        problems.append('SESSION_COOKIE_SECURE must be true in production')

    if problems:
        detail = '; '.join(problems)
        logger.critical('REFUSING TO START in production: %s', detail)
        raise RuntimeError(f'Production security checks failed: {detail}')


def _register_error_handlers(app: Flask) -> None:
    """Return JSON errors without stack traces, paths, SQL, or key material."""

    from src.api.tenancy import TenancyError

    @app.errorhandler(TenancyError)
    def _tenancy_error(exc: TenancyError):
        return jsonify({'error': 'Forbidden', 'detail': exc.detail}), 403

    @app.errorhandler(HTTPException)
    def _http_error(exc: HTTPException):
        return jsonify({'error': exc.name, 'detail': exc.description}), exc.code

    @app.errorhandler(Exception)
    def _unhandled_error(exc: Exception):
        logger.exception('Unhandled server error')
        # Never mirror exception text — it may include paths, SQL, or secrets.
        return jsonify({'error': 'Internal server error'}), 500


def create_app(config_class=Config):
    """Create and configure the Flask application."""
    app = Flask(__name__)
    app.json = MsgspecProvider(app)
    app.config.from_object(config_class)
    # Never enable Flask interactive debugger in this app factory.
    app.config['DEBUG'] = False
    app.config['PROPAGATE_EXCEPTIONS'] = False
    _assert_dev_login_safe(app)
    _assert_production_secrets(app)

    @app.before_request
    def _bind_log_context():
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            route=request.url_rule.rule if request.url_rule is not None else None, user_id=session.get('user_id')
        )

    @app.teardown_request
    def _clear_log_context(exc):
        structlog.contextvars.clear_contextvars()

    CORS(app, origins=app.config['CORS_ORIGINS'], supports_credentials=True)

    db.init_app(app)
    migrate.init_app(app, db)

    # Register models before Alembic reads SQLAlchemy metadata.
    from src.api import models  # noqa: F401
    from src.api.session_store import init_sessions
    from src.billing import models as billing_models  # noqa: F401

    init_sessions(app)
    init_limiter(app)
    register_security_middleware(app)
    _register_error_handlers(app)

    from src.api.auth import bp as auth_bp
    from src.api.billing_bp import admin_bp as admin_billing_bp
    from src.api.billing_bp import bp as billing_bp
    from src.api.integrations import bp as integrations_bp
    from src.api.msgraph_bp import bp as msgraph_bp
    from src.api.pipeline import bp as pipeline_bp
    from src.api.plaid_bp import bp as plaid_bp
    from src.api.upload import bp as upload_bp

    app.register_blueprint(auth_bp, url_prefix='/api/auth')
    app.register_blueprint(integrations_bp, url_prefix='/api/integrations')
    app.register_blueprint(plaid_bp, url_prefix='/api/plaid')
    app.register_blueprint(msgraph_bp, url_prefix='/api/msgraph')
    app.register_blueprint(upload_bp, url_prefix='/api/upload')
    app.register_blueprint(pipeline_bp, url_prefix='/api/pipeline_run')
    app.register_blueprint(billing_bp, url_prefix='/api/billing')
    app.register_blueprint(admin_billing_bp, url_prefix='/api/admin/billing')

    @app.get('/api/health')
    @limiter.exempt
    def health():
        return jsonify(
            {
                'status': 'ok',
                # Surface so operators / the SPA can detect unsafe local bypass.
                'dev_login_enabled': bool(app.config.get('ENABLE_DEV_LOGIN')),
                'flask_env': app.config.get('FLASK_ENV'),
            }
        )

    @app.get('/api/ready')
    @limiter.exempt
    def ready():
        try:
            with db.engine.connect() as connection:
                connection.execute(text('SELECT 1'))
        except SQLAlchemyError:
            return jsonify({'status': 'unavailable'}), 503
        return jsonify({'status': 'ok'})

    _register_portal_static(app)

    return app


def _register_portal_static(app: Flask) -> None:
    """Serve the built React SPA from PORTAL_STATIC_DIR (Cloud Run same-origin)."""
    static_dir = (app.config.get('PORTAL_STATIC_DIR') or '').strip()
    if not static_dir or not os.path.isdir(static_dir):
        return
    index_path = os.path.join(static_dir, 'index.html')
    if not os.path.isfile(index_path):
        logger.warning('PORTAL_STATIC_DIR set but index.html missing: %s', static_dir)
        return

    @app.route('/', defaults={'path': ''})
    @app.route('/<path:path>')
    def portal_spa(path: str):
        # API blueprints are registered first; this catch-all is for SPA routes only.
        if path.startswith('api/') or path == 'api':
            return jsonify({'error': 'Not found'}), 404
        candidate = os.path.join(static_dir, path)
        if path and os.path.isfile(candidate):
            return send_from_directory(static_dir, path)
        return send_from_directory(static_dir, 'index.html')


if __name__ == '__main__':
    create_app().run(debug=True, port=18080)
