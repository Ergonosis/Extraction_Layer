"""Encrypted CRM credentials per organization and organization admins

Revision ID: 006_crm_org_credentials
Revises: 005_crm_extracts
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op

revision = '006_crm_org_credentials'
down_revision = '005_crm_extracts'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('users', sa.Column('is_org_admin', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        'crm_credentials',
        sa.Column(
            'crm_settings_id', sa.Integer(), sa.ForeignKey('crm_settings.id', ondelete='CASCADE'), primary_key=True
        ),
        sa.Column('access_token_enc', sa.LargeBinary(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
    )
    op.execute(
        "UPDATE crm_settings SET credential_ref = NULL WHERE credential_ref = 'EXTRACTION_PORTAL_WEALTHBOX_ACCESS_TOKEN'"
    )


def downgrade():
    op.drop_table('crm_credentials')
    op.drop_column('users', 'is_org_admin')
