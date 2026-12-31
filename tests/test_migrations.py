"""Database migration behavior."""

import importlib
import logging
from pathlib import Path

import pytest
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


def test_migration_backfills_plaid_cards_and_allows_several():
    migration = importlib.import_module('migrations.versions.006_multi_plaid_cards')
    engine = sa.create_engine('sqlite://')
    with engine.begin() as connection:
        for sql in (
            (
                'CREATE TABLE integrations (id INTEGER PRIMARY KEY, status VARCHAR(32), connected_at DATETIME, '
                'updated_at DATETIME)'
            ),
            (
                'CREATE TABLE plaid_credentials (id INTEGER PRIMARY KEY, integration_id INTEGER NOT NULL UNIQUE '
                'REFERENCES integrations(id), item_id VARCHAR(255) NOT NULL)'
            ),
            (
                "INSERT INTO integrations VALUES (1, 'reauth_required', '2026-01-02 03:04:05', '2026-02-01 00:00:00'), "
                "(2, 'connecting', NULL, '2026-03-01 00:00:00')"
            ),
            "INSERT INTO plaid_credentials VALUES (1, 1, 'a'), (2, 2, 'b')",
        ):
            connection.execute(sa.text(sql))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            rows = connection.execute(
                sa.text('SELECT card_id, status, connected_at, pipeline_synced_at FROM plaid_credentials ORDER BY id')
            ).all()
            assert all(len(row.card_id) == 32 and row.card_id == row.card_id.lower() for row in rows)
            assert rows[0].card_id != rows[1].card_id
            assert [row.status for row in rows] == ['reauth_required', 'connected']
            assert rows[0].connected_at.startswith('2026-01-02') and rows[1].connected_at.startswith('2026-03-01')
            assert rows[0].pipeline_synced_at is None

            connection.execute(
                sa.text("INSERT INTO plaid_credentials (id, integration_id, item_id, card_id) VALUES (3, 1, 'c', 'x')")
            )
            with pytest.raises(RuntimeError):
                migration.downgrade()
            connection.execute(sa.text('DELETE FROM plaid_credentials WHERE id = 3'))
            migration.downgrade()
        inspector = sa.inspect(connection)
        assert [c['name'] for c in inspector.get_columns('plaid_credentials')] == ['id', 'integration_id', 'item_id']
        assert inspector.get_unique_constraints('plaid_credentials')[0]['column_names'] == ['integration_id']
