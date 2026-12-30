"""Database migration behavior."""

import importlib

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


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
