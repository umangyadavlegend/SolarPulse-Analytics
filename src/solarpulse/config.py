"""Configuration. Secrets come from environment variables only."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    max_upload_mb: float = 25.0
    mysql_host: str = "localhost"
    mysql_port: int = 3306
    mysql_database: str = "solarpulse"
    mysql_user: str = ""
    mysql_password: str = ""       # never hard-code; set SOLARPULSE_MYSQL_PASSWORD
    tesseract_cmd: str = ""        # optional full path to tesseract.exe on Windows

    @property
    def max_upload_bytes(self) -> int:
        return int(self.max_upload_mb * 1024 * 1024)

    @property
    def mysql_configured(self) -> bool:
        return bool(self.mysql_user and self.mysql_password)


def load_settings() -> Settings:
    """Read settings from the environment (optionally via a local .env file).

    A tiny .env parser is included so the core works without python-dotenv.
    Real environment variables always win over .env values.
    """
    env: dict[str, str] = {}
    for candidate in (".env", os.path.join(os.getcwd(), ".env")):
        if os.path.isfile(candidate):
            try:
                with open(candidate, encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if line and not line.startswith("#") and "=" in line:
                            key, value = line.split("=", 1)
                            env.setdefault(key.strip(), value.strip().strip('"').strip("'"))
            except OSError:
                pass
            break

    def get(name: str, default: str = "") -> str:
        return os.environ.get(name, env.get(name, default))

    try:
        max_mb = float(get("SOLARPULSE_MAX_UPLOAD_MB", "25"))
    except ValueError:
        max_mb = 25.0
    try:
        port = int(get("SOLARPULSE_MYSQL_PORT", "3306"))
    except ValueError:
        port = 3306

    return Settings(
        max_upload_mb=max_mb,
        mysql_host=get("SOLARPULSE_MYSQL_HOST", "localhost"),
        mysql_port=port,
        mysql_database=get("SOLARPULSE_MYSQL_DATABASE", "solarpulse"),
        mysql_user=get("SOLARPULSE_MYSQL_USER", ""),
        mysql_password=get("SOLARPULSE_MYSQL_PASSWORD", ""),
        tesseract_cmd=get("TESSERACT_CMD", ""),
    )
