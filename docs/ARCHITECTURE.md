# Architecture — SolarPulse Analytics

## Principle

Extraction is a **draft**; verification is the **gate**. And accounts are
**real**: no user reaches the dashboard, imports or analytics without a
verified email and a DB-backed session.

## Components

| Component | Responsibility |
|---|---|
| `webapp/` (Flask) | Pages, auth (register/OTP/login/forgot/reset), dashboard, JSON API, CSRF, rate limiting, security headers |
| `webapp/db.py` | SQLAlchemy Core schema: users, sessions (hashed tokens), OTP codes (HMAC-hashed, expiry, attempts), pending imports, imports, readings |
| `webapp/mailer.py` | Real SMTP OTP delivery; 503 when unconfigured; dev-only console log behind an explicit flag |
| `webapp/security.py` | PBKDF2-HMAC-SHA256 passwords, session/OTP hashing |
| `src/solarpulse/` | Import pipeline: detection, extractors, classification, column mapping, validation, standardisation, analytics/ML |
| Database | SQLite locally; Postgres/MySQL via `DATABASE_URL` in production |
| Email provider | Any SMTP service (Gmail App Password, Brevo, Resend, ...) |

## Auth flow

Register → OTP emailed (hashed at rest, 10-min expiry, 5 attempts,
60-second resend cooldown) → verify → login (verified accounts only) →
HttpOnly session cookie (token hashed in DB) → logout deletes the
session. Forgot password emails a reset OTP; resetting invalidates all
sessions. Auth/OTP endpoints are rate-limited and CSRF-protected;
error messages are generic where enumeration is a risk.

## Import flow (authenticated)

Upload → security checks → detection → extraction → classification →
column mapping → validation → editable preview stored as a pending
import for that user → explicit user confirmation → standardised rows
saved as that user's readings → analytics/history from verified rows
only. Photographs and unsupported files can never be confirmed into
analytics. Pending previews expire after 2 hours.

## Deployment shape

GitHub hosts the code. A backend host (Render/Railway/Fly/Docker) runs
`gunicorn run_web:app` with `SECRET_KEY`, `DATABASE_URL` and `SMTP_*`
env vars. GitHub Pages is static-only and cannot run auth, sessions,
a database or OTP email. See `DEPLOYMENT.md`.
