"""SQLAlchemy models for the portal (multi-organization schema)."""

from datetime import UTC, datetime
from uuid import uuid4

from src.api.extensions import db


def _utcnow():
    return datetime.now(UTC)


class PortalSession(db.Model):
    """Flask-Session's schema, registered once; Alembic owns table creation."""

    __tablename__ = 'sessions'
    __table_args__ = (db.Index('ix_sessions_expiry', 'expiry'),)

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.String(255), unique=True)
    data = db.Column(db.LargeBinary)
    expiry = db.Column(db.DateTime)


class SessionRevocation(db.Model):
    """Tombstone so a stale request cannot recreate a logged-out SID."""

    __tablename__ = 'session_revocations'
    __table_args__ = (db.Index('ix_session_revocations_expires_at', 'expires_at'),)

    store_id = db.Column(db.String(255), primary_key=True)
    revoked_at = db.Column(db.DateTime, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)


class RateLimitBucket(db.Model):
    __tablename__ = 'rate_limit_buckets'
    __table_args__ = (db.Index('ix_rate_limit_buckets_expires_at', 'expires_at'),)

    key = db.Column(db.String(255), primary_key=True)
    count = db.Column(db.Integer, nullable=False)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)


class Organization(db.Model):
    __tablename__ = 'organizations'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    ms_tenant_id = db.Column(db.String(36), nullable=False, unique=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)

    users = db.relationship('User', back_populates='organization')
    integrations = db.relationship('Integration', back_populates='organization')


class User(db.Model):
    __tablename__ = 'users'
    __table_args__ = (db.UniqueConstraint('organization_id', 'ms_oid', name='uq_users_org_ms_oid'),)

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(db.Integer, db.ForeignKey('organizations.id'), nullable=False, index=True)
    email = db.Column(db.String(320), nullable=False)
    display_name = db.Column(db.String(255), nullable=False)
    ms_oid = db.Column(db.String(36), nullable=False)
    is_org_admin = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    session_version = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
    last_login = db.Column(db.DateTime(timezone=True), nullable=True)

    organization = db.relationship('Organization', back_populates='users')
    integrations = db.relationship('Integration', back_populates='user')


class OrganizationInvitation(db.Model):
    __tablename__ = 'organization_invitations'
    __table_args__ = (
        db.CheckConstraint("role IN ('member', 'org_admin')", name='ck_organization_invitations_role'),
        db.CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')", name='ck_organization_invitations_status'
        ),
        db.CheckConstraint(
            "delivery_status IN ('pending', 'sent', 'captured', 'failed')",
            name='ck_organization_invitations_delivery_status',
        ),
        db.Index(
            'uq_organization_invitations_pending',
            'organization_id',
            'email',
            unique=True,
            postgresql_where=db.text("status = 'pending'"),
            sqlite_where=db.text("status = 'pending'"),
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(db.Integer, db.ForeignKey('organizations.id'), nullable=False, index=True)
    email = db.Column(db.String(320), nullable=False)
    role = db.Column(db.String(16), nullable=False, default='member')
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    invited_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    status = db.Column(db.String(16), nullable=False, default='pending')
    delivery_status = db.Column(db.String(16), nullable=False, default='pending')
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow, server_default=db.func.now())
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    accepted_at = db.Column(db.DateTime(timezone=True), nullable=True)

    organization = db.relationship('Organization')


class Integration(db.Model):
    __tablename__ = 'integrations'
    __table_args__ = (
        db.UniqueConstraint('user_id', 'provider', name='uq_integrations_user_provider'),
        db.CheckConstraint("provider IN ('plaid', 'msgraph')", name='ck_integrations_provider'),
        db.CheckConstraint(
            "status IN ('not_connected', 'connecting', 'connected', 'reauth_required', 'error')",
            name='ck_integrations_status',
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(db.Integer, db.ForeignKey('organizations.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    provider = db.Column(db.String(32), nullable=False)
    status = db.Column(db.String(32), nullable=False, default='not_connected')
    connected_account = db.Column(db.String(255), nullable=True)
    connected_at = db.Column(db.DateTime(timezone=True), nullable=True)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    organization = db.relationship('Organization', back_populates='integrations')
    user = db.relationship('User', back_populates='integrations')
    plaid_credentials = db.relationship(
        'PlaidCredential', back_populates='integration', cascade='all, delete-orphan', order_by='PlaidCredential.id'
    )
    ms_graph_credential = db.relationship(
        'MsGraphCredential', back_populates='integration', uselist=False, cascade='all, delete-orphan'
    )
    ms_graph_permissions = db.relationship(
        'MsGraphPermission', back_populates='integration', cascade='all, delete-orphan'
    )


def _new_card_id() -> str:
    return uuid4().hex


class PlaidCredential(db.Model):
    """One linked Plaid card (a single Plaid Item and its access token)."""

    __tablename__ = 'plaid_credentials'
    __table_args__ = (
        db.UniqueConstraint('card_id', name='uq_plaid_credentials_card_id'),
        db.CheckConstraint("status IN ('connected', 'reauth_required', 'error')", name='ck_plaid_credentials_status'),
    )

    id = db.Column(db.Integer, primary_key=True)
    integration_id = db.Column(db.Integer, db.ForeignKey('integrations.id'), nullable=False, index=True)
    access_token_enc = db.Column(db.LargeBinary, nullable=False)
    item_id = db.Column(db.String(255), nullable=False)
    institution_name = db.Column(db.String(255), nullable=True)
    card_id = db.Column(db.String(32), nullable=False, default=_new_card_id)
    status = db.Column(db.String(32), nullable=False, default='connected', server_default='connected')
    connected_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow, server_default=db.func.now())
    institution_id = db.Column(db.String(255), nullable=True)
    account_summary = db.Column(db.Text, nullable=True)
    pipeline_synced_at = db.Column(db.DateTime(timezone=True), nullable=True)

    integration = db.relationship('Integration', back_populates='plaid_credentials')


class MsGraphCredential(db.Model):
    __tablename__ = 'ms_graph_credentials'

    id = db.Column(db.Integer, primary_key=True)
    integration_id = db.Column(db.Integer, db.ForeignKey('integrations.id'), nullable=False, unique=True)
    access_token_enc = db.Column(db.LargeBinary, nullable=False)
    refresh_token_enc = db.Column(db.LargeBinary, nullable=False)
    token_expiry = db.Column(db.DateTime(timezone=True), nullable=True)
    scopes_granted = db.Column(db.JSON, nullable=False, default=list)

    integration = db.relationship('Integration', back_populates='ms_graph_credential')


class MsGraphPermission(db.Model):
    __tablename__ = 'ms_graph_permissions'

    id = db.Column(db.Integer, primary_key=True)
    integration_id = db.Column(db.Integer, db.ForeignKey('integrations.id'), nullable=False, index=True)
    scope = db.Column(db.String(128), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=False)
    granted_at = db.Column(db.DateTime(timezone=True), nullable=True)

    integration = db.relationship('Integration', back_populates='ms_graph_permissions')


class CrmSettings(db.Model):
    __tablename__ = 'crm_settings'
    __table_args__ = (
        db.UniqueConstraint('organization_id', 'provider', name='uq_crm_settings_org_provider'),
        db.CheckConstraint(
            "status IN ('connected', 'disabled', 'reauth_required', 'error')", name='ck_crm_settings_status'
        ),
        db.CheckConstraint("auth_type IN ('personal_token', 'oauth')", name='ck_crm_settings_auth_type'),
        db.CheckConstraint(
            "last_pull_status IS NULL OR last_pull_status IN ('succeeded', 'failed')",
            name='ck_crm_settings_last_pull_status',
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(db.Integer, db.ForeignKey('organizations.id'), nullable=False)
    provider = db.Column(db.Text, nullable=False)
    status = db.Column(db.Text, nullable=False, default='connected')
    external_account_id = db.Column(db.Text, nullable=True)
    external_account_name = db.Column(db.Text, nullable=True)
    auth_type = db.Column(db.Text, nullable=False)
    credential_ref = db.Column(db.Text, nullable=True)
    last_pulled_at = db.Column(db.DateTime(timezone=True), nullable=True)
    last_pull_status = db.Column(db.Text, nullable=True)
    last_pull_error = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow, server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow, server_default=db.func.now()
    )


class CrmCredential(db.Model):
    __tablename__ = 'crm_credentials'

    crm_settings_id = db.Column(db.Integer, db.ForeignKey('crm_settings.id', ondelete='CASCADE'), primary_key=True)
    access_token_enc = db.Column(db.LargeBinary, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow, server_default=db.func.now())
    updated_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)


class CrmPullRun(db.Model):
    __tablename__ = 'crm_pull_runs'
    __table_args__ = (
        db.CheckConstraint("status IN ('running', 'succeeded', 'failed')", name='ck_crm_pull_runs_status'),
    )

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(db.Integer, db.ForeignKey('organizations.id'), nullable=False)
    crm_settings_id = db.Column(db.Integer, db.ForeignKey('crm_settings.id', ondelete='RESTRICT'), nullable=True)
    provider = db.Column(db.Text, nullable=True)
    triggered_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    status = db.Column(db.Text, nullable=False, default='running')
    started_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow, server_default=db.func.now())
    finished_at = db.Column(db.DateTime(timezone=True), nullable=True)
    contact_count = db.Column(db.Integer, nullable=True)
    error_code = db.Column(db.Text, nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    external_account_id = db.Column(db.Text, nullable=True)


db.Index('ix_crm_pull_runs_org_started', CrmPullRun.organization_id, CrmPullRun.started_at.desc())
db.Index('ix_crm_pull_runs_settings_started', CrmPullRun.crm_settings_id, CrmPullRun.started_at.desc())


class CrmContactExtract(db.Model):
    __tablename__ = 'crm_contact_extracts'

    organization_id = db.Column(db.Integer, db.ForeignKey('organizations.id'), primary_key=True)
    provider = db.Column(db.Text, primary_key=True)
    contact_id = db.Column(db.Text, primary_key=True)
    pull_run_id = db.Column(db.Integer, db.ForeignKey('crm_pull_runs.id'), nullable=True)
    name = db.Column(db.Text, nullable=False)
    first_name = db.Column(db.Text, nullable=True)
    last_name = db.Column(db.Text, nullable=True)
    contact_type = db.Column(db.Text, nullable=False)
    tags = db.Column(db.Text, nullable=False)
    email_addresses = db.Column(db.Text, nullable=False)
    primary_phone = db.Column(db.Text, nullable=True)
    household_name = db.Column(db.Text, nullable=True)
    household_id = db.Column(db.Text, nullable=True)
    household_role = db.Column(db.Text, nullable=True)
    assigned_to = db.Column(db.Text, nullable=True)
    client_since = db.Column(db.Text, nullable=True)
    spending = db.Column(db.Float, nullable=True)
    source = db.Column(db.Text, nullable=False)
    ingested_at = db.Column(db.DateTime(timezone=True), nullable=False)
    raw_file_ref = db.Column(db.Text, nullable=True)
    pulled_at = db.Column(db.DateTime(timezone=True), nullable=False)
    pulled_by_user_id = db.Column(db.Integer, nullable=True)
