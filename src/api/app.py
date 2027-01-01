"""Flask application factory for the portal API."""

import os
import sys
import threading
from typing import Any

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
from src.api.request_origin import get_google_networks, get_request_ip, get_request_origin
from src.api.startup_migrate import is_migrations_applied, run_startup_migrations
from src.env import env_config, is_dev, is_prod
from src.log_events import LogEvent
from src.logger import logger


def _assert_dev_login_safe(app: Flask) -> None:
    """Refuse to boot if ENABLE_DEV_LOGIN is on in staging/prod."""
    enabled = env_config['ENABLE_DEV_LOGIN']
    app_env = env_config['APP_ENV']
    if enabled and not is_dev():
        logger.critical(
            f'REFUSING TO START: ENABLE_DEV_LOGIN=true while APP_ENV={app_env}. '
            'Disable ENABLE_DEV_LOGIN before deploying.'
        )
        raise RuntimeError(f'ENABLE_DEV_LOGIN cannot be enabled when APP_ENV={app_env}')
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
        logger.warning(f'ENABLE_DEV_LOGIN is enabled (APP_ENV={app_env}) — local SSO bypass active')


def _assert_production_secrets(app: Flask) -> None:
    """Refuse weak / missing secrets in staging/prod (issue #28)."""
    if is_dev():
        return

    secret = app.config.get('SECRET_KEY') or ''
    fernet = app.config.get('EXTRACTION_PORTAL_FERNET_KEY') or ''

    problems: list[str] = []
    if not secret:
        problems.append('SECRET_KEY must be set to a non-default value')
    if not fernet:
        problems.append('EXTRACTION_PORTAL_FERNET_KEY must be set')
    if not app.config.get('SESSION_COOKIE_SECURE', False):
        problems.append('SESSION_COOKIE_SECURE must be true in production')

    if problems:
        detail = '; '.join(problems)
        logger.critical(f'REFUSING TO START in production: {detail}', {'detail': detail})
        raise RuntimeError(f'Production security checks failed: {detail}')


def _assert_debug_and_testing_safe(app: Flask):
    """Refuse DEBUG outside dev and TESTING in prod."""
    if app.config.get('DEBUG') and not is_dev():
        app_env = env_config['APP_ENV']
        logger.critical(f'REFUSING TO START: DEBUG=True while APP_ENV={app_env}.')
        raise RuntimeError(f'DEBUG cannot be enabled when APP_ENV={app_env}')
    if app.config.get('TESTING') and is_prod():
        logger.critical('REFUSING TO START: TESTING=True while APP_ENV=prod.')
        raise RuntimeError('TESTING cannot be enabled when APP_ENV=prod')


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
    app.config['PROPAGATE_EXCEPTIONS'] = False
    _assert_debug_and_testing_safe(app)
    _assert_dev_login_safe(app)
    _assert_production_secrets(app)

    if not is_dev():
        threading.Thread(target=get_google_networks, daemon=True).start()

    @app.before_request
    def _bind_log_context():
        structlog.contextvars.clear_contextvars()
        log_context: dict[str, Any] = {
            'route': request.url_rule.rule if request.url_rule else None,
            'path': request.path,
            'user_id': session.get('user_id'),
            'app_env': env_config['APP_ENV'],
        }
        trace_header = request.headers.get('X-Cloud-Trace-Context') or ''
        trace_id = trace_header.split('/', 1)[0].split(';', 1)[0].strip()
        project_id = env_config.get('GCP_PROJECT_ID')
        if trace_id and project_id:
            log_context['logging.googleapis.com/trace'] = f'projects/{project_id}/traces/{trace_id}'
        structlog.contextvars.bind_contextvars(**log_context)
        structlog.contextvars.bind_contextvars(
            request_origin=get_request_origin(fallback_to_primary_origin=False), request_ip=get_request_ip()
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
    from src.api.crm_bp import bp as crm_bp
    from src.api.integrations import bp as integrations_bp
    from src.api.msgraph_bp import bp as msgraph_bp
    from src.api.pipeline import bp as pipeline_bp
    from src.api.plaid_bp import bp as plaid_bp
    from src.api.upload import bp as upload_bp

    app.register_blueprint(auth_bp, url_prefix='/api/auth')
    app.register_blueprint(integrations_bp, url_prefix='/api/integrations')
    app.register_blueprint(plaid_bp, url_prefix='/api/plaid')
    app.register_blueprint(msgraph_bp, url_prefix='/api/msgraph')
    from src.api.crm_bp.credentials import admin_bp as admin_crm_bp

    app.register_blueprint(crm_bp, url_prefix='/api/crm')
    app.register_blueprint(admin_crm_bp, url_prefix='/api/admin/crm')
    from src.api.organizations.routes import admin_bp as admin_organizations_bp
    from src.api.organizations.routes import bp as organization_members_bp

    app.register_blueprint(organization_members_bp, url_prefix='/api/organization')
    app.register_blueprint(admin_organizations_bp, url_prefix='/api/admin/organizations')
    app.register_blueprint(upload_bp, url_prefix='/api/upload')
    app.register_blueprint(pipeline_bp, url_prefix='/api/pipeline_run')
    app.register_blueprint(billing_bp, url_prefix='/api/billing')
    app.register_blueprint(admin_billing_bp, url_prefix='/api/admin/billing')

    @app.get('/api/health')
    @limiter.exempt
    def health():
        return_value = {
            'status': 'ok',
            # Surface so operators / the SPA can detect unsafe local bypass.
            'dev_login_enabled': env_config['ENABLE_DEV_LOGIN'],
            'app_env': env_config['APP_ENV'],
        }
        return jsonify(return_value)

    @app.get('/api/ready')
    @limiter.exempt
    def ready():
        route_pattern = request.url_rule.rule if request.url_rule else None
        try:
            logger.info(f'[{LogEvent.READY_PROBE.name}] Connecting to db ...', {'url': db.engine.url})
            with db.engine.connect() as connection:
                connection.execute(text('SELECT 1'))
        except SQLAlchemyError as exc:
            logger.warning(f'[{route_pattern}] Ready check failed (SQLAlchemyError): {type(exc).__name__}')
            return jsonify({'status': 'unavailable'}), 503

        logger.info(f'[{route_pattern}] Ready check ok')
        return jsonify({'status': 'ok'})

    _register_portal_static(app)
    run_startup_migrations(app)

    @app.before_request
    def _ensure_startup_migrations():
        if is_migrations_applied() or request.path in {'/api/health', '/api/ready'}:
            return
        run_startup_migrations(app)
        return

    return app


def _register_portal_static(app: Flask) -> None:
    """Serve the built React SPA from PORTAL_STATIC_DIR (Cloud Run same-origin)."""
    static_dir = (app.config.get('PORTAL_STATIC_DIR') or '').strip()
    if not static_dir or not os.path.isdir(static_dir):
        return
    index_path = os.path.join(static_dir, 'index.html')
    if not os.path.isfile(index_path):
        logger.warning(f'PORTAL_STATIC_DIR set but index.html missing: {static_dir}')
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
