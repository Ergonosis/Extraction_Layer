"""Allow several Plaid cards per integration

Revision ID: 006_multi_plaid_cards
Revises: 005_crm_extracts
Create Date: 2026-12-30
"""

from datetime import UTC, datetime
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision = '006_multi_plaid_cards'
down_revision = '005_crm_extracts'
branch_labels = None
depends_on = None

_TABLE = 'plaid_credentials'
# 001_portal_schema created this constraint without a name; this matches Postgres' default.
_NAMING = {'uq': '%(table_name)s_%(column_0_name)s_key'}
_OLD_UNIQUE = 'plaid_credentials_integration_id_key'


def upgrade():
    op.add_column(_TABLE, sa.Column('card_id', sa.String(32), nullable=True))
    op.add_column(_TABLE, sa.Column('status', sa.String(32), nullable=False, server_default='connected'))
    op.add_column(_TABLE, sa.Column('connected_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column(_TABLE, sa.Column('institution_id', sa.String(255), nullable=True))
    op.add_column(_TABLE, sa.Column('account_summary', sa.Text(), nullable=True))
    op.add_column(_TABLE, sa.Column('pipeline_synced_at', sa.DateTime(timezone=True), nullable=True))

    creds = sa.table(
        _TABLE,
        sa.column('id', sa.Integer),
        sa.column('integration_id', sa.Integer),
        sa.column('card_id', sa.String),
        sa.column('status', sa.String),
        sa.column('connected_at', sa.DateTime(timezone=True)),
    )
    integrations = sa.table(
        'integrations',
        sa.column('id', sa.Integer),
        sa.column('status', sa.String),
        sa.column('connected_at', sa.DateTime(timezone=True)),
        sa.column('updated_at', sa.DateTime(timezone=True)),
    )
    bind = op.get_bind()
    rows = bind.execute(
        sa.select(creds.c.id, integrations.c.status, integrations.c.connected_at, integrations.c.updated_at).join(
            integrations, integrations.c.id == creds.c.integration_id
        )
    ).all()
    for row_id, status, connected_at, updated_at in rows:
        bind.execute(
            creds.update()
            .where(creds.c.id == row_id)
            .values(
                card_id=uuid4().hex,
                status=status if status in ('reauth_required', 'error') else 'connected',
                connected_at=connected_at or updated_at or datetime.now(UTC),
            )
        )

    with op.batch_alter_table(_TABLE, naming_convention=_NAMING) as batch:
        batch.drop_constraint(_OLD_UNIQUE, type_='unique')
        batch.alter_column('card_id', existing_type=sa.String(32), nullable=False)
        batch.alter_column(
            'connected_at', existing_type=sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        )
        batch.create_unique_constraint('uq_plaid_credentials_card_id', ['card_id'])
        batch.create_check_constraint(
            'ck_plaid_credentials_status', "status IN ('connected', 'reauth_required', 'error')"
        )
        batch.create_index('ix_plaid_credentials_integration_id', ['integration_id'])


def downgrade():
    extra = (
        op.get_bind()
        .execute(sa.text('SELECT integration_id FROM plaid_credentials GROUP BY integration_id HAVING COUNT(*) > 1'))
        .first()
    )
    if extra is not None:
        raise RuntimeError('Cannot downgrade while a user has more than one Plaid card')

    with op.batch_alter_table(_TABLE) as batch:
        batch.drop_index('ix_plaid_credentials_integration_id')
        batch.drop_constraint('ck_plaid_credentials_status', type_='check')
        batch.drop_constraint('uq_plaid_credentials_card_id', type_='unique')
        for column in ('pipeline_synced_at', 'account_summary', 'institution_id', 'connected_at', 'status', 'card_id'):
            batch.drop_column(column)
        batch.create_unique_constraint(_OLD_UNIQUE, ['integration_id'])
