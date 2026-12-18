"""Real OTP email delivery via SMTP.

If SMTP is not configured and the explicit dev-only log flag is off,
sending raises EmailNotConfigured and the API returns HTTP 503.
The app never fakes a successful send, and OTP codes are never
returned in any HTTP response.
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage

logger = logging.getLogger("solarpulse.mailer")


class EmailNotConfigured(Exception):
    """Raised when no real email delivery route is configured."""


class EmailSendFailed(Exception):
    """Raised when the SMTP server rejects/fails the send."""


class SmtpMailer:
    """Sends OTP emails through a real SMTP server (env-configured)."""

    def __init__(self, host: str, port: int, username: str, password: str,
                 sender: str, use_tls: bool = True, timeout: float = 20.0):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.sender = sender or username
        self.use_tls = use_tls
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.host and self.sender)

    def send_otp(self, to_email: str, code: str, purpose: str) -> None:
        if not self.configured:
            raise EmailNotConfigured(
                "Email service is not configured on this server.")
        subject, intro = _otp_text(purpose)
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = to_email
        message["Subject"] = subject
        message.set_content(
            f"{intro}\n\nYour one-time code is: {code}\n\n"
            "It expires in 10 minutes. If you did not request this, "
            "you can ignore this email.\n\n— SolarPulse Analytics")
        try:
            if self.port == 465:
                context = ssl.create_default_context()
                with smtplib.SMTP_SSL(self.host, self.port,
                                      timeout=self.timeout,
                                      context=context) as server:
                    if self.username:
                        server.login(self.username, self.password)
                    server.send_message(message)
            else:
                with smtplib.SMTP(self.host, self.port,
                                  timeout=self.timeout) as server:
                    if self.use_tls:
                        server.starttls(context=ssl.create_default_context())
                    if self.username:
                        server.login(self.username, self.password)
                    server.send_message(message)
        except (OSError, smtplib.SMTPException) as exc:
            logger.exception("SMTP send failed")
            raise EmailSendFailed(
                "The verification email could not be sent. "
                "Please try again later.") from exc


class DevLogMailer:
    """LOCAL DEVELOPMENT ONLY (SOLARPULSE_DEV_OTP_LOG=1).

    Logs the OTP to the server console instead of emailing it, so a
    developer can test the flow on their own machine without SMTP.
    Off by default; never enable in production.
    """

    configured = True

    def send_otp(self, to_email: str, code: str, purpose: str) -> None:
        logger.warning(
            "[DEV ONLY] OTP for %s (%s): %s", to_email, purpose, code)
        print(f"[DEV ONLY] OTP for {to_email} ({purpose}): {code}",
              flush=True)


def _otp_text(purpose: str) -> tuple[str, str]:
    if purpose == "reset":
        return ("SolarPulse Analytics — password reset code",
                "Use this code to reset your SolarPulse Analytics password.")
    return ("SolarPulse Analytics — verify your email",
            "Welcome to SolarPulse Analytics. "
            "Use this code to verify your email address.")
