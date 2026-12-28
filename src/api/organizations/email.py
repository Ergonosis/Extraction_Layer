"""Invitation email delivery."""

from __future__ import annotations

import logging
from collections import deque

from src.email_transport import send_smtp_email, smtp_configured
from src.env import env_bool, env_config

logger = logging.getLogger(__name__)

_CAPTURED: deque[dict[str, str]] = deque(maxlen=50)


def invitation_email_enabled() -> bool:
    return env_bool('INVITATION_EMAIL_ENABLED')


def capture_mode() -> bool:
    return not invitation_email_enabled() and env_config['FLASK_ENV'] == 'development'


def captured_invitations() -> list[dict[str, str]]:
    return list(_CAPTURED)


def clear_captured_invitations() -> None:
    _CAPTURED.clear()


def send_invitation_email(*, to: str, organization_name: str, role: str, link: str) -> str:
    """Send an invitation and return its delivery status: sent, captured, or failed."""
    access = 'an organization admin' if role == 'org_admin' else 'a member'
    subject = f'You are invited to join {organization_name} on Ergonosis Portal'
    body = (
        f'You have been invited to join {organization_name} on Ergonosis Portal as {access}.\n\n'
        f'Open this link and sign in with your organization Microsoft account:\n{link}\n\n'
        'This invitation expires in 7 days and can be used once.\n'
    )
    if capture_mode():
        _CAPTURED.append({'to': to, 'subject': subject, 'body': body, 'link': link})
        logger.info('invitation email captured for local development')
        return 'captured'
    if not invitation_email_enabled() or not smtp_configured():
        logger.error('invitation email is not configured; set INVITATION_EMAIL_ENABLED and SMTP settings')
        return 'failed'
    try:
        send_smtp_email(recipients=[to], subject=subject, body=body, timeout=15)
    except Exception as exc:
        logger.error('invitation email delivery failed: %s', type(exc).__name__)
        return 'failed'
    return 'sent'
