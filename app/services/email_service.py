"""
app/services/email_service.py

Configurable SMTP email delivery service for DevTrace password recovery.

Uses Python's standard library (smtplib + email.message.EmailMessage) so no
external mail dependencies are required. Never logs credentials, raw reset
tokens, or reset URLs.
"""

from email.message import EmailMessage
import html
import logging
import smtplib
import ssl
from urllib.parse import quote, urlsplit

from app.core.config import settings

logger = logging.getLogger(__name__)


class EmailDeliveryError(Exception):
    """Raised when an outgoing email cannot be delivered."""


class EmailNotConfiguredError(EmailDeliveryError):
    """Raised when SMTP settings are incomplete or unconfigured."""


def is_smtp_configured() -> bool:
    """Return True only when required SMTP host and sender settings are present."""
    return bool(settings.smtp_host.strip() and settings.smtp_from_email.strip())


def build_password_reset_url(raw_token: str) -> str:
    """
    Construct the frontend password reset URL strictly from server-configured
    FRONTEND_URL to prevent host-header injection and open redirects.
    """
    base_url = settings.frontend_url.strip().rstrip("/")
    parsed = urlsplit(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise EmailDeliveryError("Server FRONTEND_URL is not a valid HTTP(S) URL.")

    encoded_token = quote(raw_token, safe="")
    return f"{base_url}/reset-password?token={encoded_token}"


def render_password_reset_email(
    *,
    recipient_name: str,
    reset_url: str,
    expires_in_minutes: int,
) -> tuple[str, str, str]:
    """Return (subject, plain_text_body, html_body) for a password reset email."""
    display_name = (recipient_name or "").strip() or "there"
    safe_name = html.escape(display_name)
    safe_url = html.escape(reset_url, quote=True)

    subject = "Reset your DevTrace password"

    text_body = (
        f"Hi {display_name},\n\n"
        "We received a request to reset the password for your DevTrace account.\n\n"
        "Use the link below to choose a new password:\n"
        f"{reset_url}\n\n"
        f"This link will expire in {expires_in_minutes} minutes and can only be used once.\n\n"
        "If you did not request a password reset, you can safely ignore this email. "
        "Your password will remain unchanged.\n\n"
        "— The DevTrace Team\n"
    )

    html_body = f"""<!DOCTYPE html>
<html lang="en">
  <body style="margin:0;padding:24px;background-color:#0c0e14;color:#f3f4f6;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
    <div style="max-width:520px;margin:0 auto;background-color:#141721;border:1px solid #242938;border-radius:10px;padding:32px 28px;">
      <div style="margin-bottom:20px;">
        <span style="display:inline-block;padding:6px 10px;border-radius:6px;background-color:#6366f1;color:#ffffff;font-weight:700;font-size:14px;letter-spacing:-0.01em;">
          DevTrace
        </span>
      </div>
      <h1 style="margin:0 0 12px;font-size:20px;line-height:1.3;color:#f3f4f6;">
        Reset your password
      </h1>
      <p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:#d1d5db;">
        Hi {safe_name},
      </p>
      <p style="margin:0 0 20px;font-size:14px;line-height:1.6;color:#d1d5db;">
        We received a request to reset the password for your DevTrace account. Click the button below to set a new password.
      </p>
      <div style="margin:24px 0;">
        <a href="{safe_url}"
           style="display:inline-block;padding:11px 20px;border-radius:6px;background-color:#6366f1;color:#ffffff;font-weight:600;font-size:14px;text-decoration:none;">
          Reset Password
        </a>
      </div>
      <p style="margin:0 0 12px;font-size:13px;line-height:1.6;color:#9ca3af;">
        If the button does not work, copy and paste this link into your browser:
      </p>
      <p style="margin:0 0 20px;font-size:12px;line-height:1.5;word-break:break-all;color:#818cf8;">
        {safe_url}
      </p>
      <p style="margin:0 0 12px;font-size:13px;line-height:1.6;color:#9ca3af;">
        This link expires in <strong>{expires_in_minutes} minutes</strong> and can only be used once.
      </p>
      <hr style="border:none;border-top:1px solid #242938;margin:20px 0;" />
      <p style="margin:0;font-size:12px;line-height:1.6;color:#6b7280;">
        If you did not request a password reset, you can safely ignore this email. Your password will remain unchanged.
      </p>
    </div>
  </body>
</html>
"""
    return subject, text_body, html_body


def send_password_reset_email(
    *,
    to_email: str,
    recipient_name: str,
    raw_token: str,
    expires_in_minutes: int,
) -> None:
    """
    Send a password reset email via configured SMTP server.

    Raises EmailNotConfiguredError when SMTP is not configured, or
    EmailDeliveryError if delivery fails. Never logs credentials or tokens.
    """
    if not is_smtp_configured():
        logger.warning("Password reset email requested while SMTP is not configured.")
        raise EmailNotConfiguredError(
            "Password reset email delivery is not configured on the server."
        )

    reset_url = build_password_reset_url(raw_token)
    subject, text_body, html_body = render_password_reset_email(
        recipient_name=recipient_name,
        reset_url=reset_url,
        expires_in_minutes=expires_in_minutes,
    )

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.smtp_from_email.strip()
    message["To"] = to_email
    message.set_content(text_body)
    message.add_alternative(html_body, subtype="html")

    smtp_host = settings.smtp_host.strip()
    smtp_port = settings.smtp_port
    smtp_username = settings.smtp_username.strip()
    smtp_password = settings.smtp_password.get_secret_value()
    timeout = settings.smtp_timeout_seconds

    try:
        if settings.smtp_use_ssl:
            context = ssl.create_default_context()
            with smtplib.SMTP_SSL(
                smtp_host, smtp_port, timeout=timeout, context=context
            ) as server:
                if smtp_username:
                    server.login(smtp_username, smtp_password)
                server.send_message(message)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=timeout) as server:
                server.ehlo()
                if settings.smtp_use_tls:
                    context = ssl.create_default_context()
                    server.starttls(context=context)
                    server.ehlo()
                if smtp_username:
                    server.login(smtp_username, smtp_password)
                server.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        logger.error(
            "Password reset email delivery failed via SMTP host=%s port=%s (%s)",
            smtp_host,
            smtp_port,
            type(exc).__name__,
        )
        raise EmailDeliveryError("Failed to deliver password reset email.") from exc
