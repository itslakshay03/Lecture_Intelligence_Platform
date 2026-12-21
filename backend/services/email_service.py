"""Transactional account emails: password reset and email verification.

Delivery goes through any SMTP server; the deployed instance uses Brevo's SMTP
relay (smtp-relay.brevo.com, port 587, STARTTLS). Credentials come from the
environment (SMTP_HOST / SMTP_PORT / SMTP_USERNAME / SMTP_PASSWORD /
SMTP_FROM_EMAIL), never from the repository.

With no SMTP configured the message is logged instead of sent, so local
development and the demo account keep working without secrets. Sending never
raises into a request handler: a mail failure must not turn a successful
password-reset request into a 500.
"""

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from typing import Optional
from urllib.parse import quote

import config

logger = logging.getLogger("email_service")


def email_delivery_configured() -> bool:
    """True when enough SMTP settings exist to attempt a real send."""
    return bool(config.SMTP_HOST and config.SMTP_FROM_EMAIL)


def build_reset_url(token: str) -> str:
    return f"{config.PUBLIC_APP_URL}/reset-password?token={quote(token)}"


def build_verify_url(token: str) -> str:
    return f"{config.PUBLIC_APP_URL}/verify-email?token={quote(token)}"


def _log_undelivered(to_email: str, subject: str, text_body: str) -> None:
    if config.IS_PRODUCTION:
        logger.warning(
            "SMTP is not configured; account email to %s (%s) was not delivered.",
            to_email,
            subject,
        )
    else:
        # Development only: print the link so the flow can be finished by hand.
        logger.warning(
            "SMTP is not configured; account email to %s (%s) was not delivered. "
            "Development copy:\n%s",
            to_email,
            subject,
            text_body,
        )


def send_email(
    to_email: str,
    subject: str,
    text_body: str,
    html_body: Optional[str] = None,
) -> bool:
    """Sends one email. Returns True when the SMTP server accepted it."""
    if not email_delivery_configured():
        _log_undelivered(to_email, subject, text_body)
        return False

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = formataddr((config.SMTP_FROM_NAME, config.SMTP_FROM_EMAIL))
    message["To"] = to_email
    message.set_content(text_body)
    if html_body:
        message.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as smtp:
            smtp.ehlo()
            if config.SMTP_USE_TLS:
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
            if config.SMTP_USERNAME:
                smtp.login(config.SMTP_USERNAME, config.SMTP_PASSWORD)
            smtp.send_message(message)
        logger.info("Sent '%s' email to %s", subject, to_email)
        return True
    except (smtplib.SMTPException, OSError) as exc:
        logger.error("Failed to send '%s' email to %s: %s", subject, to_email, exc)
        return False


def send_password_reset_email(to_email: str, name: str, reset_url: str, minutes: int) -> bool:
    subject = "Reset your LectraAI password"
    text_body = (
        f"Hi {name},\n\n"
        "Someone (hopefully you) asked to reset the password for your LectraAI account.\n"
        f"Use this link within {minutes} minutes to choose a new password:\n\n"
        f"{reset_url}\n\n"
        "The link can be used once. If you did not ask for this, you can ignore this "
        "email and your password will stay the same.\n\n"
        "- LectraAI"
    )
    html_body = (
        f"<p>Hi {name},</p>"
        "<p>Someone (hopefully you) asked to reset the password for your LectraAI account.</p>"
        f"<p>Use this link within {minutes} minutes to choose a new password:</p>"
        f'<p><a href="{reset_url}">Reset my password</a></p>'
        "<p>The link can be used once. If you did not ask for this, you can ignore this "
        "email and your password will stay the same.</p>"
        "<p>- LectraAI</p>"
    )
    return send_email(to_email, subject, text_body, html_body)


def send_verification_email(to_email: str, name: str, verify_url: str, hours: int) -> bool:
    subject = "Verify your LectraAI email address"
    text_body = (
        f"Hi {name},\n\n"
        "Confirm this email address for your LectraAI account by opening the link below.\n"
        f"The link is valid for {hours} hours:\n\n"
        f"{verify_url}\n\n"
        "You can keep using LectraAI without verifying; the link only confirms the "
        "address belongs to you.\n\n"
        "- LectraAI"
    )
    html_body = (
        f"<p>Hi {name},</p>"
        "<p>Confirm this email address for your LectraAI account.</p>"
        f'<p><a href="{verify_url}">Verify my email</a></p>'
        f"<p>The link is valid for {hours} hours. You can keep using LectraAI without "
        "verifying; the link only confirms the address belongs to you.</p>"
        "<p>- LectraAI</p>"
    )
    return send_email(to_email, subject, text_body, html_body)
