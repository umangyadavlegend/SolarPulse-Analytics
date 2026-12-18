"""Database layer (SQLAlchemy Core).

SQLite by default for local development. Set DATABASE_URL to a
PostgreSQL (postgresql+psycopg://...) or MySQL (mysql+pymysql://...)
URL in production and the same schema/code runs unchanged.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from sqlalchemy import (Boolean, Column, DateTime, Float, ForeignKey,
                        Index, Integer, MetaData, String, Table, Text,
                        create_engine, text)
from sqlalchemy.engine import Engine

metadata = MetaData()

users = Table(
    "users", metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String(80), nullable=False),
    Column("email", String(254), nullable=False, unique=True, index=True),
    Column("password_hash", String(512), nullable=False),
    Column("is_verified", Boolean, nullable=False, default=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

sessions = Table(
    "sessions", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"),
           nullable=False, index=True),
    # Only the SHA-256 hash of the session token is stored.
    Column("token_hash", String(64), nullable=False, unique=True, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
)

otp_codes = Table(
    "otp_codes", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"),
           nullable=False, index=True),
    Column("purpose", String(20), nullable=False),  # "register" | "reset"
    # HMAC-SHA256 of the code with a per-code salt; never the code itself.
    Column("code_hash", String(64), nullable=False),
    Column("salt", String(64), nullable=False),
    Column("attempts", Integer, nullable=False, default=0),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("consumed_at", DateTime(timezone=True), nullable=True),
)

imports = Table(
    "imports", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"),
           nullable=False, index=True),
    Column("filename", String(255), nullable=False),
    Column("detected_format", String(32), nullable=False),
    Column("category", String(48), nullable=False),
    Column("status", String(24), nullable=False),  # imported|reference|rejected
    Column("row_count", Integer, nullable=False, default=0),
    Column("validation_summary", String(512), nullable=False, default=""),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

pending_imports = Table(
    "pending_imports", metadata,
    Column("id", String(36), primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"),
           nullable=False, index=True),
    Column("filename", String(255), nullable=False),
    Column("detected_format", String(32), nullable=False),
    Column("category", String(48), nullable=False),
    Column("classification_reason", Text, nullable=False, default=""),
    Column("rows_json", Text, nullable=False, default="[]"),
    Column("mapping_json", Text, nullable=False, default="{}"),
    Column("validation_json", Text, nullable=False, default="{}"),
    Column("warnings_json", Text, nullable=False, default="[]"),
    Column("errors_json", Text, nullable=False, default="[]"),
    Column("text_preview", Text, nullable=False, default=""),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
)

readings = Table(
    "readings", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"),
           nullable=False, index=True),
    Column("import_id", Integer, ForeignKey("imports.id", ondelete="CASCADE"),
           nullable=False, index=True),
    Column("timestamp", String(40), nullable=True),
    Column("irradiance_w_m2", Float, nullable=True),
    Column("temperature_c", Float, nullable=True),
    Column("humidity_pct", Float, nullable=True),
    Column("wind_speed_ms", Float, nullable=True),
    Column("voltage_v", Float, nullable=True),
    Column("current_a", Float, nullable=True),
    Column("power_w", Float, nullable=True),
    Column("energy_kwh", Float, nullable=True),
    Column("panel_efficiency_pct", Float, nullable=True),
    Column("cloud_cover_pct", Float, nullable=True),
    Column("extra_json", Text, nullable=False, default="{}"),
)

alert_dismissals = Table(
    "alert_dismissals", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"),
           nullable=False, index=True),
    # Stable alert key (rule + subject) from webapp.alerts.
    Column("alert_key", String(160), nullable=False),
    Column("dismissed_at", DateTime(timezone=True), nullable=False),
)
# New table only: metadata.create_all creates it on existing
# production DBs too, so no migration is needed.
Index("ix_alert_dismissals_user_key", alert_dismissals.c.user_id,
      alert_dismissals.c.alert_key, unique=True)

# Per-user impact settings (tariff / CO2 factor). New table only,
# created by create_all on existing DBs; defaults apply when absent.
user_settings = Table(
    "user_settings", metadata,
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"),
           primary_key=True),
    Column("tariff_inr_per_kwh", Float, nullable=False, default=8.0),
    Column("co2_kg_per_kwh", Float, nullable=False, default=0.82),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

# Panel photo visual-analysis results. The raw photo is never stored,
# only the heuristic result JSON. New table only (create_all-safe).
photo_analyses = Table(
    "photo_analyses", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"),
           nullable=False, index=True),
    Column("plant", String(80), nullable=False, default=""),
    Column("filename", String(255), nullable=False, default=""),
    Column("result_json", Text, nullable=False, default="{}"),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

# Composite indexes for the hot per-user queries (analytics, history,
# delete, export). create_all builds them on fresh DBs; make_engine also
# tries CREATE INDEX IF NOT EXISTS so existing production tables gain
# them without a migration or startup failure.
Index("ix_readings_user_import", readings.c.user_id, readings.c.import_id)
Index("ix_readings_user_ts", readings.c.user_id, readings.c.timestamp)
Index("ix_imports_user_created", imports.c.user_id, imports.c.created_at)

NUMERIC_READING_FIELDS = [
    "irradiance_w_m2", "temperature_c", "humidity_pct", "wind_speed_ms",
    "voltage_v", "current_a", "power_w", "energy_kwh",
    "panel_efficiency_pct", "cloud_cover_pct",
]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def normalise_database_url(url: str) -> str:
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    if url.startswith("mysql://"):
        return "mysql+pymysql://" + url[len("mysql://"):]
    return url


def make_engine(database_url: str) -> Engine:
    url = normalise_database_url(database_url)
    connect_args = {}
    if url.startswith("sqlite"):
        connect_args = {"check_same_thread": False}
        # Ensure the parent directory exists for file-based SQLite.
        path = url.split("sqlite:///", 1)[-1] if "sqlite:///" in url else ""
        if path and path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            os.makedirs(directory, exist_ok=True)
    engine = create_engine(url, connect_args=connect_args, pool_pre_ping=True)
    metadata.create_all(engine)
    # Existing production DBs: create_all does not add indexes to tables
    # that already exist, so add them idempotently. Any failure (e.g.
    # restricted DB user) must never break startup.
    for ddl in (
        "CREATE INDEX IF NOT EXISTS ix_readings_user_import "
        "ON readings (user_id, import_id)",
        "CREATE INDEX IF NOT EXISTS ix_readings_user_ts "
        "ON readings (user_id, timestamp)",
        "CREATE INDEX IF NOT EXISTS ix_imports_user_created "
        "ON imports (user_id, created_at)",
    ):
        try:
            with engine.begin() as conn:
                conn.execute(text(ddl))
        except Exception:
            pass
    return engine
