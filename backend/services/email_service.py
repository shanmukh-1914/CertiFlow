"""SMTP email delivery service for password reset OTP messages."""

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


class EmailDeliveryError(Exception):
    """Raised when an OTP email cannot be configured or delivered via SMTP."""


def _parse_bool(value: str, default: bool = True) -> bool:
    """Parse boolean environment variable values safely."""
    cleaned = value.strip().lower()
    if not cleaned:
        return default
    return cleaned in {"1", "true", "yes", "on"}


def _get_smtp_settings() -> dict[str, str | int | bool]:
    """Read SMTP configuration from environment variables without hardcoding secrets."""
    host = os.getenv("EMAIL_HOST", "").strip()
    port_raw = os.getenv("EMAIL_PORT", "587").strip()
    username = os.getenv("EMAIL_USERNAME", "").strip()
    password = os.getenv("EMAIL_PASSWORD", "")
    email_from = os.getenv("EMAIL_FROM", "").strip() or username
    use_tls = _parse_bool(os.getenv("EMAIL_USE_TLS", "true"), default=True)

    if not host or not username or not password or not email_from:
        raise EmailDeliveryError(
            "Email service is not configured. Please set EMAIL_HOST, EMAIL_PORT, "
            "EMAIL_USERNAME, EMAIL_PASSWORD, and EMAIL_FROM."
        )

    try:
        port = int(port_raw)
    except ValueError as exc:
        raise EmailDeliveryError("EMAIL_PORT must be a valid integer.") from exc

    return {
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "email_from": email_from,
        "use_tls": use_tls,
    }


def send_password_reset_otp_email(
    recipient_email: str,
    otp_code: str,
    expires_minutes: int = 10,
) -> None:
    """Send a 6-digit password reset OTP email via configured SMTP server."""
    from backend.services.testing_fakes import testing_fake_enabled

    if testing_fake_enabled("TESTING_FAKE_EMAIL"):
        otp_file = os.getenv("TESTING_FAKE_EMAIL_FILE", "").strip()
        if not otp_file:
            raise EmailDeliveryError(
                "TESTING_FAKE_EMAIL_FILE is required when the fake email service is enabled."
            )
        try:
            Path(otp_file).write_text(f"{otp_code}\n", encoding="utf-8")
        except OSError as exc:
            raise EmailDeliveryError("Unable to record the testing OTP.") from exc
        return

    settings = _get_smtp_settings()
    host = str(settings["host"])
    port = int(settings["port"])
    username = str(settings["username"])
    password = str(settings["password"])
    email_from = str(settings["email_from"])
    use_tls = bool(settings["use_tls"])

    message = EmailMessage()
    message["Subject"] = "CertiFlow Password Reset Verification Code"
    message["From"] = email_from
    message["To"] = recipient_email

    plain_body = (
        "CertiFlow Password Reset Request\n\n"
        f"Your 6-digit verification code is: {otp_code}\n\n"
        f"This code will expire in {expires_minutes} minutes.\n"
        "If you did not request a password reset, you can safely ignore this email."
    )
    html_body = f"""
    <html>
      <body style="font-family: Arial, sans-serif; background-color: #F7F4EE; color: #493A2D; padding: 24px;">
        <div style="max-width: 520px; margin: 0 auto; background: #FFFFFF; border: 1px solid #E6DDD0; border-radius: 14px; padding: 28px;">
          <h2 style="margin-top: 0; color: #493A2D;">CertiFlow Password Reset</h2>
          <p>Use the 6-digit verification code below to reset your password:</p>
          <div style="margin: 20px 0; padding: 14px 20px; background: #F7F4EE; border-radius: 10px; text-align: center; font-size: 28px; font-weight: 700; letter-spacing: 6px; color: #E9964D;">
            {otp_code}
          </div>
          <p style="font-size: 14px; color: #766556;">
            This code expires in <strong>{expires_minutes} minutes</strong>. Never share this code with anyone.
          </p>
          <p style="font-size: 13px; color: #766556; margin-bottom: 0;">
            If you did not request a password reset, you can safely ignore this message.
          </p>
        </div>
      </body>
    </html>
    """

    message.set_content(plain_body)
    message.add_alternative(html_body, subtype="html")

    tls_context = ssl.create_default_context()
    try:
        if port == 465 and use_tls:
            with smtplib.SMTP_SSL(host, port, timeout=15, context=tls_context) as smtp:
                smtp.login(username, password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=15) as smtp:
                smtp.ehlo()
                if use_tls:
                    smtp.starttls(context=tls_context)
                    smtp.ehlo()
                smtp.login(username, password)
                smtp.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        logger.error("Failed to send password reset OTP email via SMTP: %s", exc.__class__.__name__)
        raise EmailDeliveryError("Unable to send verification email at this time.") from exc

