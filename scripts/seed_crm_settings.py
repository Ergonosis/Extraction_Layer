"""Seed Wealthbox settings for one organization in the local development database."""

import argparse

from sqlalchemy.engine import make_url

from src.api.app import create_app
from src.api.extensions import db
from src.api.models import CrmSettings, Organization, User
from src.env import env_config


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--organization-id', type=int, required=True)
    parser.add_argument('--org-admin-email', help='Email of an existing user in the organization to make an admin.')
    args = parser.parse_args()
    if env_config['FLASK_ENV'] != 'development':
        raise SystemExit('This seed script only runs in development.')

    app = create_app()
    with app.app_context():
        url = make_url(app.config['SQLALCHEMY_DATABASE_URI'])
        if url.host not in ('localhost', '127.0.0.1', '::1'):
            raise SystemExit('This seed script only runs against a local database.')
        if db.session.get(Organization, args.organization_id) is None:
            raise SystemExit('Organization not found.')
        if args.org_admin_email:
            email = args.org_admin_email.strip().lower()
            users = User.query.filter_by(organization_id=args.organization_id).all()
            user = next((item for item in users if item.email.lower() == email), None)
            if user is None:
                raise SystemExit('User not found in this organization.')
            user.is_org_admin = True
            db.session.commit()
            print(f'Designated user {user.id} as an admin of organization {args.organization_id}.')
        existing = CrmSettings.query.filter_by(organization_id=args.organization_id, provider='wealthbox').one_or_none()
        if existing is None:
            db.session.add(
                CrmSettings(
                    organization_id=args.organization_id,
                    provider='wealthbox',
                    status='connected',
                    auth_type='personal_token',
                    credential_ref=None,
                )
            )
            db.session.commit()
            print(f'Added Wealthbox CRM settings for organization {args.organization_id}.')
        else:
            print(f'Organization {args.organization_id} already has Wealthbox CRM settings.')


if __name__ == '__main__':
    main()
