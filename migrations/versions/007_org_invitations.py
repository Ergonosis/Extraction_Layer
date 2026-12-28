"""Organization invitations and user deactivation

Revision ID: 007_org_invitations
Revises: 006_crm_org_credentials
Create Date: 2026-12-27
"""

import sqlalchemy as sa
from alembic import op

revision = '007_org_invitations'
down_revision = '006_crm_org_credentials'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('users', sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column('users', sa.Column('session_version', sa.Integer(), nullable=False, server_default='0'))
    op.create_table(
        'organization_invitations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('organization_id', sa.Integer(), sa.ForeignKey('organizations.id'), nullable=False),
        sa.Column('email', sa.String(320), nullable=False),
        sa.Column('role', sa.String(16), nullable=False),
        sa.Column('token_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('invited_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('delivery_status', sa.String(16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('member', 'org_admin')", name='ck_organization_invitations_role'),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')", name='ck_organization_invitations_status'
        ),
        sa.CheckConstraint(
            "delivery_status IN ('pending', 'sent', 'captured', 'failed')",
            name='ck_organization_invitations_delivery_status',
        ),
    )
    op.create_index('ix_organization_invitations_organization_id', 'organization_invitations', ['organization_id'])
    op.create_index(
        'uq_organization_invitations_pending',
        'organization_invitations',
        ['organization_id', 'email'],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
        sqlite_where=sa.text("status = 'pending'"),
    )


def downgrade():
    op.drop_table('organization_invitations')
    op.drop_column('users', 'session_version')
    op.drop_column('users', 'is_active')
