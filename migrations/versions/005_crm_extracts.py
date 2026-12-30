"""CRM settings, credentials, pull history, contact extracts, and organization invitations

Revision ID: 005_crm_extracts
Revises: 004_billing_schema
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op

revision = '005_crm_extracts'
down_revision = '004_billing_schema'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'crm_settings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('organization_id', sa.Integer(), sa.ForeignKey('organizations.id'), nullable=False),
        sa.Column('provider', sa.Text(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('external_account_id', sa.Text(), nullable=True),
        sa.Column('external_account_name', sa.Text(), nullable=True),
        sa.Column('auth_type', sa.Text(), nullable=False),
        sa.Column('credential_ref', sa.Text(), nullable=True),
        sa.Column('last_pulled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_pull_status', sa.Text(), nullable=True),
        sa.Column('last_pull_error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('organization_id', 'provider', name='uq_crm_settings_org_provider'),
        sa.CheckConstraint(
            "status IN ('connected', 'disabled', 'reauth_required', 'error')", name='ck_crm_settings_status'
        ),
        sa.CheckConstraint("auth_type IN ('personal_token', 'oauth')", name='ck_crm_settings_auth_type'),
        sa.CheckConstraint(
            "last_pull_status IS NULL OR last_pull_status IN ('succeeded', 'failed')",
            name='ck_crm_settings_last_pull_status',
        ),
    )
    op.create_table(
        'crm_pull_runs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('organization_id', sa.Integer(), sa.ForeignKey('organizations.id'), nullable=False),
        sa.Column(
            'crm_settings_id', sa.Integer(), sa.ForeignKey('crm_settings.id', ondelete='RESTRICT'), nullable=True
        ),
        sa.Column('provider', sa.Text(), nullable=True),
        sa.Column('triggered_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('contact_count', sa.Integer(), nullable=True),
        sa.Column('error_code', sa.Text(), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('external_account_id', sa.Text(), nullable=True),
        sa.CheckConstraint("status IN ('running', 'succeeded', 'failed')", name='ck_crm_pull_runs_status'),
    )
    op.create_index('ix_crm_pull_runs_org_started', 'crm_pull_runs', ['organization_id', sa.text('started_at DESC')])
    op.create_index(
        'ix_crm_pull_runs_settings_started', 'crm_pull_runs', ['crm_settings_id', sa.text('started_at DESC')]
    )
    op.create_table(
        'crm_contact_extracts',
        sa.Column('organization_id', sa.Integer(), sa.ForeignKey('organizations.id'), nullable=False),
        sa.Column('provider', sa.Text(), nullable=False),
        sa.Column('contact_id', sa.Text(), nullable=False),
        sa.Column('pull_run_id', sa.Integer(), sa.ForeignKey('crm_pull_runs.id'), nullable=True),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('first_name', sa.Text(), nullable=True),
        sa.Column('last_name', sa.Text(), nullable=True),
        sa.Column('contact_type', sa.Text(), nullable=False),
        sa.Column('tags', sa.Text(), nullable=False),
        sa.Column('email_addresses', sa.Text(), nullable=False),
        sa.Column('primary_phone', sa.Text(), nullable=True),
        sa.Column('household_name', sa.Text(), nullable=True),
        sa.Column('household_id', sa.Text(), nullable=True),
        sa.Column('household_role', sa.Text(), nullable=True),
        sa.Column('assigned_to', sa.Text(), nullable=True),
        sa.Column('client_since', sa.Text(), nullable=True),
        sa.Column('spending', sa.Float(), nullable=True),
        sa.Column('source', sa.Text(), nullable=False),
        sa.Column('ingested_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('raw_file_ref', sa.Text(), nullable=True),
        sa.Column('pulled_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('pulled_by_user_id', sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint('organization_id', 'provider', 'contact_id'),
    )
    op.create_table(
        'crm_credentials',
        sa.Column(
            'crm_settings_id', sa.Integer(), sa.ForeignKey('crm_settings.id', ondelete='CASCADE'), primary_key=True
        ),
        sa.Column('access_token_enc', sa.LargeBinary(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_by_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
    )
    op.add_column('users', sa.Column('is_org_admin', sa.Boolean(), nullable=False, server_default=sa.false()))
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
    op.drop_column('users', 'is_org_admin')
    op.drop_table('crm_credentials')
    op.drop_table('crm_contact_extracts')
    op.drop_table('crm_pull_runs')
    op.drop_table('crm_settings')
