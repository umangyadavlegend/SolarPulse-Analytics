"""Environment-based configuration. Secrets come from env vars only."""
from __future__ import annotations

import os
import secrets as _secrets


def _load_dotenv() -> None:
    """Tiny .env loader (real environment variables always win)."""
    for candidate in (".env", os.path.join(os.getcwd(), ".env")):
        if os.path.isfile(candidate):
            try:
                with open(candidate, encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if line and not line.startswith("#") and "=" in line:
                            key, value = line.split("=", 1)
                            os.environ.setdefault(
                                key.strip(),
                                value.strip().strip('"').strip("'"))
            except OSError:
                pass
            break


def _bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def load_config(overrides: dict | None = None) -> dict:
    _load_dotenv()
    secret = os.environ.get("SECRET_KEY", "")
    config = {
        # If SECRET_KEY is unset we generate an ephemeral one so the app
        # still runs locally; sessions/OTPs then invalidate on restart.
        # Production deployments MUST set a stable SECRET_KEY.
        "SECRET_KEY": secret or _secrets.token_urlsafe(48),
        "SECRET_KEY_FROM_ENV": bool(secret),
        "DATABASE_URL": os.environ.get(
            "DATABASE_URL", "sqlite:///instance/solarpulse.db"),
        "SMTP_HOST": os.environ.get("SMTP_HOST", ""),
        "SMTP_PORT": _int("SMTP_PORT", 587),
        "SMTP_USERNAME": os.environ.get("SMTP_USERNAME", ""),
        "SMTP_PASSWORD": os.environ.get("SMTP_PASSWORD", ""),
        "SMTP_FROM": os.environ.get("SMTP_FROM", ""),
        "SMTP_TLS": _bool("SMTP_TLS", True),
        # HTTPS email API (required where SMTP ports are blocked,
        # e.g. Render free web services). Preferred when set.
        "BREVO_API_KEY": os.environ.get("BREVO_API_KEY", ""),
        "EMAIL_FROM": os.environ.get("EMAIL_FROM", ""),
        "EMAIL_FROM_NAME": os.environ.get(
            "EMAIL_FROM_NAME", "SolarPulse Analytics"),
        # Local development only; never enable in production.
        "DEV_OTP_LOG": _bool("SOLARPULSE_DEV_OTP_LOG", False),
        "COOKIE_SECURE": _bool("COOKIE_SECURE", False),
        "SESSION_DAYS": _int("SESSION_DAYS", 7),
        "OTP_EXPIRY_MINUTES": _int("OTP_EXPIRY_MINUTES", 10),
        "OTP_MAX_ATTEMPTS": _int("OTP_MAX_ATTEMPTS", 5),
        "OTP_RESEND_COOLDOWN_SECONDS": _int(
            "OTP_RESEND_COOLDOWN_SECONDS", 60),
        # Optional AI summary provider (Smart Insights works without).
        "OPENAI_API_KEY": os.environ.get("OPENAI_API_KEY", ""),
        "GEMINI_API_KEY": os.environ.get("GEMINI_API_KEY", ""),
        "MAX_UPLOAD_MB": float(os.environ.get(
            "SOLARPULSE_MAX_UPLOAD_MB", "25") or 25),
        "TESTING": False,
    }
    config["MAX_CONTENT_LENGTH"] = int(config["MAX_UPLOAD_MB"] * 1024 * 1024)
    if overrides:
        config.update(overrides)
        if "MAX_UPLOAD_MB" in overrides:
            config["MAX_CONTENT_LENGTH"] = int(
                config["MAX_UPLOAD_MB"] * 1024 * 1024)
    return config
