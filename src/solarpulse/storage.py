"""Storage for verified, standardised rows.

* MySQL via SQLAlchemy + PyMySQL (optional; credentials from .env only)
* SQLite via the standard library (zero-install local demo)
* CSV export

Only canonical-schema fields are written to the database table; extra
source columns stay in the CSV export / original file.
"""
from __future__ import annotations

import csv
import os
import sqlite3
from typing import Any

from .config import Settings, load_settings
from .standardization import CANONICAL_SCHEMA

_FIELDS = list(CANONICAL_SCHEMA.keys())

_CREATE_SQLITE = """
CREATE TABLE IF NOT EXISTS solar_measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT, irradiance_w_m2 REAL, temperature_c REAL,
    humidity_pct REAL, wind_speed_ms REAL, voltage_v REAL,
    current_a REAL, power_w REAL, energy_kwh REAL,
    panel_efficiency_pct REAL, cloud_cover_pct REAL,
    source_file TEXT, imported_at TEXT DEFAULT CURRENT_TIMESTAMP
)"""

_CREATE_MYSQL = """
CREATE TABLE IF NOT EXISTS solar_measurements (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    timestamp DATETIME NULL, irradiance_w_m2 DOUBLE NULL,
    temperature_c DOUBLE NULL, humidity_pct DOUBLE NULL,
    wind_speed_ms DOUBLE NULL, voltage_v DOUBLE NULL,
    current_a DOUBLE NULL, power_w DOUBLE NULL, energy_kwh DOUBLE NULL,
    panel_efficiency_pct DOUBLE NULL, cloud_cover_pct DOUBLE NULL,
    source_file VARCHAR(255) NULL,
    imported_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""


def _values(row: dict[str, Any], source_file: str) -> tuple:
    return tuple(row.get(f) for f in _FIELDS) + (source_file,)


def save_to_sqlite(rows: list[dict[str, Any]], db_path: str = "data/solarpulse.db",
                   source_file: str = "") -> int:
    directory = os.path.dirname(db_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    placeholders = ", ".join("?" * (len(_FIELDS) + 1))
    columns = ", ".join(_FIELDS + ["source_file"])
    with sqlite3.connect(db_path) as conn:
        conn.execute(_CREATE_SQLITE)
        conn.executemany(
            f"INSERT INTO solar_measurements ({columns}) VALUES ({placeholders})",
            [_values(r, source_file) for r in rows])
    return len(rows)


def save_to_csv(rows: list[dict[str, Any]], path: str) -> int:
    columns: list[str] = []
    for row in rows:
        for k in row:
            if k not in columns:
                columns.append(k)
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def save_to_mysql(rows: list[dict[str, Any]], source_file: str = "",
                  settings: Settings | None = None) -> int:
    """Insert verified rows into MySQL. Raises RuntimeError with a clear,
    actionable message when SQLAlchemy/PyMySQL or credentials are missing."""
    settings = settings or load_settings()
    if not settings.mysql_configured:
        raise RuntimeError(
            "MySQL is not configured. Copy .env.example to .env and set "
            "SOLARPULSE_MYSQL_USER / SOLARPULSE_MYSQL_PASSWORD (never put "
            "credentials in code).")
    try:
        from sqlalchemy import create_engine, text  # optional
    except ImportError as exc:
        raise RuntimeError(
            "MySQL support needs SQLAlchemy + PyMySQL. In PowerShell run: "
            ".\\.venv\\Scripts\\python.exe -m pip install SQLAlchemy PyMySQL") from exc

    from urllib.parse import quote_plus
    url = (f"mysql+pymysql://{quote_plus(settings.mysql_user)}:"
           f"{quote_plus(settings.mysql_password)}@{settings.mysql_host}:"
           f"{settings.mysql_port}/{settings.mysql_database}")
    columns = ", ".join(_FIELDS + ["source_file"])
    placeholders = ", ".join(f":{f}" for f in _FIELDS + ["source_file"])
    params = [dict(zip(_FIELDS + ["source_file"], _values(r, source_file)))
              for r in rows]
    engine = create_engine(url, pool_pre_ping=True)
    with engine.begin() as conn:
        conn.execute(text(_CREATE_MYSQL))
        conn.execute(text(
            f"INSERT INTO solar_measurements ({columns}) VALUES ({placeholders})"),
            params)
    return len(rows)
