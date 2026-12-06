"""Add free_account flag to organization_billing

Revision ID: 006_billing_free_account
Revises: 004_billing_schema
Create Date: 2026-12-06
"""

from alembic import op

revision = '006_billing_free_account'
down_revision = '004_billing_schema'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """
        ALTER TABLE organization_billing
        ADD COLUMN IF NOT EXISTS free_account BOOLEAN NOT NULL DEFAULT FALSE
        """
    )


def downgrade():
    op.execute('ALTER TABLE organization_billing DROP COLUMN IF EXISTS free_account')
