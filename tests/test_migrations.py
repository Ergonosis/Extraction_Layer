"""Database migration behavior."""

import importlib
import logging
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from flask import Flask
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy


def test_migration_logging_setup_keeps_app_loggers_enabled():
    migrations = Path(__file__).resolve().parent.parent / 'migrations'
    config = Config(str(migrations / 'alembic.ini'))
    config.set_main_option('script_location', str(migrations))
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
    Migrate(app, SQLAlchemy(app))

    app_logger = logging.getLogger('src.api.organizations.email')
    loggers = [logging.getLogger(name) for name in ('', 'sqlalchemy.engine', 'alembic', 'flask_migrate')]
    saved = [(lg, lg.level, lg.handlers[:], lg.disabled) for lg in [*loggers, app_logger]]
    app_logger.disabled = False
    try:
        with app.app_context():
            command.current(config)
        assert not app_logger.disabled
    finally:
        for lg, level, handlers, disabled in saved:
            lg.setLevel(level)
            lg.handlers[:] = handlers
            lg.disabled = disabled


def test_migration_keeps_existing_users_active():
    migration = importlib.import_module('migrations.versions.005_crm_extracts')
    engine = sa.create_engine('sqlite://')
    with engine.begin() as connection:
        connection.execute(sa.text('CREATE TABLE organizations (id INTEGER PRIMARY KEY)'))
        connection.execute(sa.text('CREATE TABLE users (id INTEGER PRIMARY KEY)'))
        connection.execute(sa.text('INSERT INTO users (id) VALUES (1)'))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            row = connection.execute(sa.text('SELECT is_active, session_version, is_org_admin FROM users')).one()
            assert tuple(row) == (1, 0, 0)
            migration.downgrade()
        inspector = sa.inspect(connection)
        assert set(inspector.get_table_names()) == {'organizations', 'users'}
        assert [column['name'] for column in inspector.get_columns('users')] == ['id']
