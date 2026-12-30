"""Shared SMTP transport using the portal's existing mail server settings."""

from __future__ import annotations

import smtplib
from email.message import EmailMessage


def smtp_configured() -> bool:
    from src.billing.settings import billing_email_from, billing_smtp_host

    return bool(billing_smtp_host() and billing_email_from())


def send_smtp_email(*, recipients: list[str], subject: str, body: str, timeout: float = 30) -> None:
    """Deliver a plain-text email; raises on missing configuration or delivery failure."""
    from src.billing.settings import (
        billing_email_from,
        billing_smtp_host,
        billing_smtp_password,
        billing_smtp_port,
        billing_smtp_use_tls,
        billing_smtp_user,
    )

    host = billing_smtp_host()
    from_addr = billing_email_from()
    if not host or not from_addr:
        raise RuntimeError('SMTP host and sender are required')

    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = from_addr
    msg['To'] = ', '.join(recipients)
    msg.set_content(body)

    with smtplib.SMTP(host, billing_smtp_port(), timeout=timeout) as smtp:
        if billing_smtp_use_tls():
            smtp.starttls()
        user = billing_smtp_user()
        password = billing_smtp_password()
        if user:
            smtp.login(user, password)
        smtp.send_message(msg)
