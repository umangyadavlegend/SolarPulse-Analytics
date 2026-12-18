"""All HTTP routes: pages, authentication and the authenticated API."""
from __future__ import annotations

import json
import secrets
import time
import uuid
from collections import defaultdict, deque
from datetime import timedelta
from functools import wraps

from flask import (Blueprint, Response, current_app, flash, g, jsonify,
                   redirect, render_template, request, url_for)
from sqlalchemy import delete, func, insert, select, update

from solarpulse.analytics import correlation, daily_energy, predict_power, summarise
from solarpulse.config import Settings
from solarpulse.models import FileCategory
from solarpulse.classification import solar_relevance
from solarpulse.pipeline import process_bytes, verify_and_standardise
from solarpulse.standardization import CANONICAL_SCHEMA

from . import db as dbmod
from .alerts import build_alerts
from .charts import build_charts
from .exporter import clean_extracted_text, export_rows, normalise_format
from .exporter import safe_filename
from .forecast import build_forecast
from .innovate import (DEFAULT_CO2_KG_PER_KWH,
                       DEFAULT_TARIFF_INR_PER_KWH, health_scores,
                       impact, leaderboard, map_data, recommendations,
                       simulate)
from .insights import answer_question, build_insights, maybe_llm_summary
from .photo import analyse_photo
from .prediction import predict_with_model, public_model, train_model
from .reports import build_report
from .mailer import EmailNotConfigured, EmailSendFailed
from .security import (hash_otp, hash_password, hash_token, new_otp_code,
                       new_session_token, password_problem, valid_email,
                       verify_password)

bp = Blueprint("main", __name__)

SESSION_COOKIE = "solarpulse_session"
CSRF_COOKIE = "solarpulse_csrf"

# Simple in-memory rate limiting (per process). For multi-instance
# deployments put a reverse-proxy/WAF limit in front as well.
_rate_buckets: dict[str, deque] = defaultdict(deque)


def _rate_limited(key: str, limit: int, window_seconds: int) -> bool:
    now = time.monotonic()
    bucket = _rate_buckets[key]
    while bucket and bucket[0] <= now - window_seconds:
        bucket.popleft()
    if len(bucket) >= limit:
        return True
    bucket.append(now)
    return False


def _engine():
    return current_app.extensions["db_engine"]


def _mailer():
    return current_app.extensions["mailer"]


def _cfg(key):
    return current_app.config[key]


# ----------------------------------------------------------------------
# CSRF (double-submit cookie) + current user, wired in __init__.py
# ----------------------------------------------------------------------
def csrf_token() -> str:
    token = request.cookies.get(CSRF_COOKIE)
    if not token:
        token = getattr(g, "new_csrf_token", None) or secrets.token_urlsafe(32)
        g.new_csrf_token = token
    return token


def check_csrf() -> bool:
    cookie = request.cookies.get(CSRF_COOKIE, "")
    supplied = (request.headers.get("X-CSRF-Token")
                or request.form.get("csrf_token", ""))
    return bool(cookie) and secrets.compare_digest(cookie, supplied or "")


def load_current_user():
    g.user = None
    token = request.cookies.get(SESSION_COOKIE, "")
    if not token:
        return
    with _engine().connect() as conn:
        row = conn.execute(
            select(dbmod.users, dbmod.sessions.c.expires_at)
            .join(dbmod.sessions,
                  dbmod.sessions.c.user_id == dbmod.users.c.id)
            .where(dbmod.sessions.c.token_hash == hash_token(token))
        ).mappings().first()
    if row is None:
        return
    expires = row["expires_at"]
    if expires.tzinfo is None:
        from datetime import timezone
        expires = expires.replace(tzinfo=timezone.utc)
    if expires <= dbmod.utcnow() or not row["is_verified"]:
        return
    g.user = {"id": row["id"], "name": row["name"], "email": row["email"],
              "is_verified": bool(row["is_verified"]),
              "created_at": row["created_at"]}


def login_required_page(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            flash("Please log in to continue.", "info")
            return redirect(url_for("main.login"))
        return view(*args, **kwargs)
    return wrapped


def login_required_api(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return jsonify(error="Authentication required."), 401
        return view(*args, **kwargs)
    return wrapped


# ----------------------------------------------------------------------
# OTP helpers
# ----------------------------------------------------------------------
def _issue_otp(conn, user_id: int, purpose: str) -> str:
    """Invalidate previous codes, store a fresh hashed code, return it."""
    conn.execute(
        update(dbmod.otp_codes)
        .where(dbmod.otp_codes.c.user_id == user_id,
               dbmod.otp_codes.c.purpose == purpose,
               dbmod.otp_codes.c.consumed_at.is_(None))
        .values(consumed_at=dbmod.utcnow()))
    code = new_otp_code()
    salt = secrets.token_hex(16)
    now = dbmod.utcnow()
    conn.execute(insert(dbmod.otp_codes).values(
        user_id=user_id, purpose=purpose, salt=salt,
        code_hash=hash_otp(code, salt, _cfg("SECRET_KEY")),
        attempts=0, created_at=now,
        expires_at=now + timedelta(minutes=_cfg("OTP_EXPIRY_MINUTES"))))
    return code


def _verify_otp(conn, user_id: int, purpose: str, code: str) -> str | None:
    """Return None on success (code consumed), else an error message."""
    row = conn.execute(
        select(dbmod.otp_codes)
        .where(dbmod.otp_codes.c.user_id == user_id,
               dbmod.otp_codes.c.purpose == purpose,
               dbmod.otp_codes.c.consumed_at.is_(None))
        .order_by(dbmod.otp_codes.c.id.desc())
    ).mappings().first()
    if row is None:
        return "No active code. Request a new code and try again."
    expires = row["expires_at"]
    if expires.tzinfo is None:
        from datetime import timezone
        expires = expires.replace(tzinfo=timezone.utc)
    if expires <= dbmod.utcnow():
        conn.execute(update(dbmod.otp_codes)
                     .where(dbmod.otp_codes.c.id == row["id"])
                     .values(consumed_at=dbmod.utcnow()))
        return "That code has expired. Request a new code."
    if row["attempts"] >= _cfg("OTP_MAX_ATTEMPTS"):
        return "Too many incorrect attempts. Request a new code."
    candidate = hash_otp((code or "").strip(), row["salt"],
                         _cfg("SECRET_KEY"))
    if not secrets.compare_digest(candidate, row["code_hash"]):
        conn.execute(update(dbmod.otp_codes)
                     .where(dbmod.otp_codes.c.id == row["id"])
                     .values(attempts=row["attempts"] + 1))
        return "Incorrect code. Please check and try again."
    conn.execute(update(dbmod.otp_codes)
                 .where(dbmod.otp_codes.c.id == row["id"])
                 .values(consumed_at=dbmod.utcnow()))
    return None


def _otp_cooldown_active(conn, user_id: int, purpose: str) -> bool:
    cooldown = _cfg("OTP_RESEND_COOLDOWN_SECONDS")
    if cooldown <= 0:
        return False
    last = conn.execute(
        select(func.max(dbmod.otp_codes.c.created_at))
        .where(dbmod.otp_codes.c.user_id == user_id,
               dbmod.otp_codes.c.purpose == purpose)
    ).scalar()
    if last is None:
        return False
    if last.tzinfo is None:
        from datetime import timezone
        last = last.replace(tzinfo=timezone.utc)
    return (dbmod.utcnow() - last).total_seconds() < cooldown


def _find_user(conn, email: str):
    return conn.execute(
        select(dbmod.users).where(dbmod.users.c.email == email)
    ).mappings().first()


def _email_unavailable_response(template: str, **context):
    flash("Email service is not configured on this server, so "
          "verification codes cannot be sent yet. Please contact the "
          "site administrator.", "error")
    return render_template(template, **context), 503


# ----------------------------------------------------------------------
# Public pages
# ----------------------------------------------------------------------
@bp.route("/")
def index():
    if g.user is not None:
        return redirect(url_for("main.dashboard"))
    return render_template("index.html")


@bp.route("/health")
def health():
    return jsonify(status="ok", service="solarpulse-analytics")


@bp.route("/faq")
def faq():
    return render_template("faq.html")


# ----------------------------------------------------------------------
# PWA: manifest (static), service worker at root scope, offline page,
# and runtime-generated icons (no binary files in the repo).
# ----------------------------------------------------------------------
@bp.route("/sw.js")
def service_worker():
    response = current_app.send_static_file("sw.js")
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    response.content_type = "application/javascript"
    return response


@bp.route("/offline")
def offline():
    return render_template("offline.html")


@bp.route("/icons/icon-<int:size>.png")
def pwa_icon(size: int):
    if size not in (32, 180, 192, 512):
        return jsonify(error="Not found."), 404
    import io as _io

    from PIL import Image, ImageDraw
    img = Image.new("RGB", (size, size), (11, 18, 38))  # navy
    draw = ImageDraw.Draw(img)
    # Sun
    r = size * 0.20
    cx, cy = size * 0.5, size * 0.36
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(245, 158, 11))
    for angle in range(0, 360, 45):
        import math as _math
        x1 = cx + _math.cos(_math.radians(angle)) * r * 1.25
        y1 = cy + _math.sin(_math.radians(angle)) * r * 1.25
        x2 = cx + _math.cos(_math.radians(angle)) * r * 1.6
        y2 = cy + _math.sin(_math.radians(angle)) * r * 1.6
        draw.line([x1, y1, x2, y2], fill=(251, 191, 36),
                  width=max(2, size // 64))
    # Panel grid
    x0, y0, x1, y1 = size * 0.18, size * 0.66, size * 0.82, size * 0.88
    draw.rectangle([x0, y0, x1, y1], fill=(29, 78, 216),
                   outline=(147, 197, 253), width=max(2, size // 96))
    for i in range(1, 4):
        x = x0 + (x1 - x0) * i / 4
        draw.line([x, y0, x, y1], fill=(147, 197, 253),
                  width=max(1, size // 128))
    draw.line([x0, (y0 + y1) / 2, x1, (y0 + y1) / 2],
              fill=(147, 197, 253), width=max(1, size // 128))
    buffer = _io.BytesIO()
    img.save(buffer, format="PNG")
    response = Response(buffer.getvalue(), content_type="image/png")
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


@bp.route("/profile", methods=["GET", "POST"])
@login_required_page
def profile():
    if request.method == "POST":
        action = request.form.get("action", "")
        if action == "update_name":
            name = request.form.get("name", "").strip()
            if len(name) < 2 or len(name) > 80:
                flash("Please enter your name (2-80 characters).", "error")
            else:
                with _engine().begin() as conn:
                    conn.execute(update(dbmod.users)
                                 .where(dbmod.users.c.id == g.user["id"])
                                 .values(name=name))
                g.user["name"] = name
                flash("Display name updated.", "success")
            return redirect(url_for("main.profile"))
        if action == "change_password":
            current = request.form.get("current_password", "")
            new = request.form.get("new_password", "")
            confirm = request.form.get("confirm_password", "")
            if _rate_limited(f"pwchange:{g.user['id']}", 10, 600):
                flash("Too many attempts. Please wait a few minutes.",
                      "error")
                return redirect(url_for("main.profile"))
            problem = password_problem(new)
            if problem is None and new != confirm:
                problem = "New passwords do not match."
            if problem:
                flash(problem, "error")
                return redirect(url_for("main.profile"))
            with _engine().begin() as conn:
                user = conn.execute(
                    select(dbmod.users).where(
                        dbmod.users.c.id == g.user["id"])
                ).mappings().first()
                if user is None or not verify_password(
                        current, user["password_hash"]):
                    flash("Current password is incorrect.", "error")
                    return redirect(url_for("main.profile"))
                conn.execute(update(dbmod.users)
                             .where(dbmod.users.c.id == g.user["id"])
                             .values(password_hash=hash_password(new)))
                # Sign out other sessions; keep this one working.
                token = request.cookies.get(SESSION_COOKIE, "")
                conn.execute(delete(dbmod.sessions).where(
                    dbmod.sessions.c.user_id == g.user["id"],
                    dbmod.sessions.c.token_hash != hash_token(token)))
            flash("Password changed. Other sessions were signed out.",
                  "success")
            return redirect(url_for("main.profile"))
        flash("Unknown action.", "error")
        return redirect(url_for("main.profile"))
    with _engine().connect() as conn:
        import_count = conn.execute(
            select(func.count()).select_from(dbmod.imports).where(
                dbmod.imports.c.user_id == g.user["id"])).scalar() or 0
        reading_count = conn.execute(
            select(func.count()).select_from(dbmod.readings).where(
                dbmod.readings.c.user_id == g.user["id"])).scalar() or 0
    return render_template("profile.html", user=g.user,
                           import_count=import_count,
                           reading_count=reading_count)


# ----------------------------------------------------------------------
# Registration + email verification
# ----------------------------------------------------------------------
@bp.route("/register", methods=["GET", "POST"])
def register():
    if g.user is not None:
        return redirect(url_for("main.dashboard"))
    if request.method == "GET":
        return render_template("register.html")
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    confirm = request.form.get("confirm_password", "")
    if _rate_limited(f"register:{request.remote_addr}:{email}", 10, 600):
        flash("Too many attempts. Please wait a few minutes.", "error")
        return render_template("register.html", name=name, email=email), 429
    problem = None
    if len(name) < 2 or len(name) > 80:
        problem = "Please enter your name (2–80 characters)."
    elif not valid_email(email):
        problem = "Please enter a valid email address."
    elif password_problem(password):
        problem = password_problem(password)
    elif password != confirm:
        problem = "Passwords do not match."
    if problem:
        flash(problem, "error")
        return render_template("register.html", name=name, email=email), 400
    if not _mailer().configured:
        return _email_unavailable_response(
            "register.html", name=name, email=email)

    with _engine().begin() as conn:
        existing = _find_user(conn, email)
        if existing is not None and existing["is_verified"]:
            flash("An account with this email already exists. "
                  "Please log in instead.", "error")
            return render_template("register.html", name=name,
                                   email=email), 409
        if existing is not None:
            # Unverified account: re-send a verification code (with
            # cooldown) instead of creating a duplicate.
            if _otp_cooldown_active(conn, existing["id"], "register"):
                flash("A verification code was sent recently. "
                      "Please check your inbox.", "info")
                return redirect(url_for("main.verify", email=email))
            code = _issue_otp(conn, existing["id"], "register")
            user_id = existing["id"]
        else:
            result = conn.execute(insert(dbmod.users).values(
                name=name, email=email,
                password_hash=hash_password(password),
                is_verified=False, created_at=dbmod.utcnow()))
            user_id = result.inserted_primary_key[0]
            code = _issue_otp(conn, user_id, "register")
    try:
        _mailer().send_otp(email, code, "register")
    except (EmailNotConfigured, EmailSendFailed) as exc:
        # Roll back a brand-new unverified account so the user can retry
        # cleanly once email works; never pretend the code was sent.
        with _engine().begin() as conn:
            user = _find_user(conn, email)
            if user is not None and not user["is_verified"]:
                conn.execute(delete(dbmod.otp_codes).where(
                    dbmod.otp_codes.c.user_id == user["id"]))
                conn.execute(delete(dbmod.users).where(
                    dbmod.users.c.id == user["id"]))
        flash(str(exc), "error")
        return render_template("register.html", name=name, email=email), 503
    flash("We sent a 6-digit verification code to your email.", "success")
    return redirect(url_for("main.verify", email=email))


@bp.route("/verify", methods=["GET", "POST"])
def verify():
    email = (request.values.get("email", "") or "").strip().lower()
    if request.method == "GET":
        return render_template("verify.html", email=email)
    code = request.form.get("code", "").strip()
    if _rate_limited(f"verify:{request.remote_addr}:{email}", 20, 600):
        flash("Too many attempts. Please wait a few minutes.", "error")
        return render_template("verify.html", email=email), 429
    with _engine().begin() as conn:
        user = _find_user(conn, email)
        if user is None:
            flash("Incorrect code. Please check and try again.", "error")
            return render_template("verify.html", email=email), 400
        if user["is_verified"]:
            flash("Your email is already verified. Please log in.", "info")
            return redirect(url_for("main.login"))
        error = _verify_otp(conn, user["id"], "register", code)
        if error:
            flash(error, "error")
            return render_template("verify.html", email=email), 400
        conn.execute(update(dbmod.users)
                     .where(dbmod.users.c.id == user["id"])
                     .values(is_verified=True))
    flash("Email verified. You can now log in.", "success")
    return redirect(url_for("main.login"))


@bp.route("/resend-otp", methods=["POST"])
def resend_otp():
    email = request.form.get("email", "").strip().lower()
    purpose = request.form.get("purpose", "register")
    if purpose not in ("register", "reset"):
        purpose = "register"
    target = "main.verify" if purpose == "register" else "main.reset_password"
    if _rate_limited(f"resend:{request.remote_addr}:{email}", 10, 600):
        flash("Too many attempts. Please wait a few minutes.", "error")
        return redirect(url_for(target, email=email))
    if not _mailer().configured:
        flash("Email service is not configured on this server.", "error")
        return redirect(url_for(target, email=email)), 503
    code = None
    with _engine().begin() as conn:
        user = _find_user(conn, email)
        eligible = user is not None and (
            (purpose == "register" and not user["is_verified"])
            or (purpose == "reset" and user["is_verified"]))
        if eligible and not _otp_cooldown_active(conn, user["id"], purpose):
            code = _issue_otp(conn, user["id"], purpose)
    if code is not None:
        try:
            _mailer().send_otp(email, code, purpose)
        except (EmailNotConfigured, EmailSendFailed) as exc:
            flash(str(exc), "error")
            return redirect(url_for(target, email=email)), 503
    # Generic wording either way (no account enumeration).
    flash("If an account needs a code, a new one has been sent. "
          "Codes can be re-sent once a minute.", "info")
    return redirect(url_for(target, email=email))


# ----------------------------------------------------------------------
# Login / logout
# ----------------------------------------------------------------------
@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(url_for("main.dashboard"))
    if request.method == "GET":
        return render_template("login.html")
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    if _rate_limited(f"login:{request.remote_addr}:{email}", 20, 600):
        flash("Too many login attempts. Please wait a few minutes.",
              "error")
        return render_template("login.html", email=email), 429
    with _engine().begin() as conn:
        user = _find_user(conn, email)
        if user is None or not verify_password(
                password, user["password_hash"]):
            flash("Invalid email or password.", "error")
            return render_template("login.html", email=email), 401
        if not user["is_verified"]:
            flash("Please verify your email first — we can send you a "
                  "new code.", "info")
            return redirect(url_for("main.verify", email=email))
        token = new_session_token()
        now = dbmod.utcnow()
        conn.execute(insert(dbmod.sessions).values(
            user_id=user["id"], token_hash=hash_token(token),
            created_at=now,
            expires_at=now + timedelta(days=_cfg("SESSION_DAYS"))))
    response = redirect(url_for("main.dashboard"))
    response.set_cookie(
        SESSION_COOKIE, token, httponly=True, samesite="Lax",
        secure=_cfg("COOKIE_SECURE"),
        max_age=_cfg("SESSION_DAYS") * 86400, path="/")
    # Rotate the CSRF cookie on login.
    response.set_cookie(
        CSRF_COOKIE, secrets.token_urlsafe(32), httponly=False,
        samesite="Lax", secure=_cfg("COOKIE_SECURE"), path="/")
    flash(f"Welcome back, {user['name']}.", "success")
    return response


@bp.route("/logout", methods=["POST"])
def logout():
    token = request.cookies.get(SESSION_COOKIE, "")
    if token:
        with _engine().begin() as conn:
            conn.execute(delete(dbmod.sessions).where(
                dbmod.sessions.c.token_hash == hash_token(token)))
    response = redirect(url_for("main.index"))
    response.delete_cookie(SESSION_COOKIE, path="/")
    flash("You have been logged out.", "info")
    return response


# ----------------------------------------------------------------------
# Forgot / reset password (OTP)
# ----------------------------------------------------------------------
@bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "GET":
        return render_template("forgot.html")
    email = request.form.get("email", "").strip().lower()
    if _rate_limited(f"forgot:{request.remote_addr}:{email}", 10, 600):
        flash("Too many attempts. Please wait a few minutes.", "error")
        return render_template("forgot.html", email=email), 429
    if not _mailer().configured:
        return _email_unavailable_response("forgot.html", email=email)
    code = None
    with _engine().begin() as conn:
        user = _find_user(conn, email)
        if (user is not None and user["is_verified"]
                and not _otp_cooldown_active(conn, user["id"], "reset")):
            code = _issue_otp(conn, user["id"], "reset")
    if code is not None:
        try:
            _mailer().send_otp(email, code, "reset")
        except (EmailNotConfigured, EmailSendFailed) as exc:
            flash(str(exc), "error")
            return render_template("forgot.html", email=email), 503
    flash("If an account exists for that email, a reset code has been "
          "sent.", "info")
    return redirect(url_for("main.reset_password", email=email))


@bp.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    email = (request.values.get("email", "") or "").strip().lower()
    if request.method == "GET":
        return render_template("reset.html", email=email)
    code = request.form.get("code", "").strip()
    password = request.form.get("password", "")
    confirm = request.form.get("confirm_password", "")
    if _rate_limited(f"reset:{request.remote_addr}:{email}", 20, 600):
        flash("Too many attempts. Please wait a few minutes.", "error")
        return render_template("reset.html", email=email), 429
    problem = password_problem(password)
    if problem is None and password != confirm:
        problem = "Passwords do not match."
    if problem:
        flash(problem, "error")
        return render_template("reset.html", email=email), 400
    with _engine().begin() as conn:
        user = _find_user(conn, email)
        if user is None or not user["is_verified"]:
            flash("Incorrect code. Please check and try again.", "error")
            return render_template("reset.html", email=email), 400
        error = _verify_otp(conn, user["id"], "reset", code)
        if error:
            flash(error, "error")
            return render_template("reset.html", email=email), 400
        conn.execute(update(dbmod.users)
                     .where(dbmod.users.c.id == user["id"])
                     .values(password_hash=hash_password(password)))
        # Invalidate every existing session after a password reset.
        conn.execute(delete(dbmod.sessions).where(
            dbmod.sessions.c.user_id == user["id"]))
    flash("Password updated. Please log in with your new password.",
          "success")
    return redirect(url_for("main.login"))


# ----------------------------------------------------------------------
# Dashboard + authenticated API
# ----------------------------------------------------------------------
@bp.route("/dashboard")
@login_required_page
def dashboard():
    """Overview page: summary + quick links (features live on their
    own pages below, like a normal multi-page website)."""
    return render_template("dashboard.html", user=g.user,
                           schema=CANONICAL_SCHEMA)


# Separate page per feature. Endpoint name -> (path, template).
FEATURE_PAGES = [
    ("/import", "import_data", "pages/import.html"),
    ("/analytics", "analytics_page", "pages/analytics.html"),
    ("/alerts", "alerts_page", "pages/alerts.html"),
    ("/prediction", "prediction_page", "pages/prediction.html"),
    ("/forecast", "forecast_page", "pages/forecast.html"),
    ("/twin", "twin_page", "pages/twin.html"),
    ("/impact", "impact_page", "pages/impact.html"),
    # /health stays the JSON health-check; the page is /panel-health.
    ("/panel-health", "panel_health", "pages/panel-health.html"),
    ("/map", "map_page", "pages/map.html"),
    ("/leaderboard", "leaderboard_page", "pages/leaderboard.html"),
    ("/recommendations", "recommendations_page",
     "pages/recommendations.html"),
    ("/photo", "photo_page", "pages/photo.html"),
    ("/assistant", "assistant_page", "pages/assistant.html"),
    ("/history", "history_page", "pages/history.html"),
]


def _feature_page_view(template):
    def view():
        return render_template(template, user=g.user,
                               schema=CANONICAL_SCHEMA)
    return login_required_page(view)


for _path, _endpoint, _template in FEATURE_PAGES:
    bp.add_url_rule(_path, endpoint=_endpoint,
                    view_func=_feature_page_view(_template))


@bp.route("/api/me")
@login_required_api
def api_me():
    return jsonify(user=g.user)


@bp.route("/api/imports/upload", methods=["POST"])
@login_required_api
def api_upload():
    uploaded = request.files.get("file")
    if uploaded is None or not uploaded.filename:
        return jsonify(error="Please choose a file to upload."), 400
    data = uploaded.read()
    settings = Settings(max_upload_mb=float(_cfg("MAX_UPLOAD_MB")))
    result = process_bytes(uploaded.filename, data, settings)
    pending_id = str(uuid.uuid4())
    now = dbmod.utcnow()
    with _engine().begin() as conn:
        conn.execute(insert(dbmod.pending_imports).values(
            id=pending_id, user_id=g.user["id"],
            filename=result.filename,
            detected_format=result.detection.detected_format,
            category=result.category.value,
            classification_reason=result.classification_reason,
            rows_json=json.dumps(result.rows, default=str),
            mapping_json=json.dumps(result.suggested_mapping),
            validation_json=json.dumps(result.validation.to_dict()),
            warnings_json=json.dumps(result.warnings),
            errors_json=json.dumps(result.errors),
            text_preview=result.text[:20000],
            created_at=now, expires_at=now + timedelta(hours=2)))
    solar = solar_relevance(
        result.detection.detected_format, result.rows, result.text,
        category=result.category, mapping=result.suggested_mapping)
    preview_rows = result.rows[:100]
    validation = result.validation.to_dict()
    validation["issues"] = validation.get("issues", [])[:50]
    clean_text, text_truncated = clean_extracted_text(result.text)
    return jsonify(
        pending_id=pending_id,
        filename=result.filename,
        detected_format=result.detection.detected_format,
        category=result.category.value,
        classification_reason=result.classification_reason,
        columns=result.columns,
        suggested_mapping=result.suggested_mapping,
        rows=preview_rows,
        total_rows=len(result.rows),
        preview_truncated=len(result.rows) > len(preview_rows),
        validation=validation,
        warnings=result.warnings,
        errors=result.errors,
        detected_parameters=result.detected_parameters,
        text_preview=clean_text,
        text_truncated=text_truncated,
        solar=solar,
        importable=result.category not in (
            FileCategory.SOLAR_PANEL_PHOTOGRAPH,
            FileCategory.UNSUPPORTED_OR_UNRELATED)
        and bool(result.rows) and solar["import_allowed"],
    )



@bp.route("/api/imports/<pending_id>/preview", methods=["DELETE"])
@bp.route("/api/imports/<pending_id>/clear", methods=["DELETE"])
@login_required_api
def api_clear_preview(pending_id: str):
    """Discard a pending extraction preview (clear/remove chosen file).

    Ownership enforced: another user's preview is indistinguishable
    from a missing one (404). CSRF is enforced globally for DELETE.
    Imported data, analytics and history are untouched.
    """
    with _engine().begin() as conn:
        deleted = conn.execute(delete(dbmod.pending_imports).where(
            dbmod.pending_imports.c.id == pending_id,
            dbmod.pending_imports.c.user_id == g.user["id"])).rowcount
    if not deleted:
        return jsonify(error="Import preview not found or already "
                             "cleared."), 404
    return jsonify(ok=True, cleared=True)


@bp.route("/api/imports/<pending_id>/confirm", methods=["POST"])
@login_required_api
def api_confirm_import(pending_id: str):
    payload = request.get_json(silent=True) or {}
    if payload.get("user_confirmed") is not True:
        return jsonify(error="Please review the extracted data and tick "
                             "the confirmation box before importing."), 400
    edited_rows = payload.get("rows")
    if edited_rows is not None and not isinstance(edited_rows, list):
        return jsonify(error="Edited rows must be a list."), 400
    with _engine().begin() as conn:
        pending = conn.execute(
            select(dbmod.pending_imports).where(
                dbmod.pending_imports.c.id == pending_id,
                dbmod.pending_imports.c.user_id == g.user["id"])
        ).mappings().first()
        if pending is None:
            return jsonify(error="Import preview not found or expired."), 404
        expires = pending["expires_at"]
        if expires.tzinfo is None:
            from datetime import timezone
            expires = expires.replace(tzinfo=timezone.utc)
        if expires <= dbmod.utcnow():
            conn.execute(delete(dbmod.pending_imports).where(
                dbmod.pending_imports.c.id == pending_id))
            return jsonify(error="Import preview expired. "
                                 "Please upload the file again."), 410
        category = FileCategory(pending["category"])
        original_rows = json.loads(pending["rows_json"])
        # Recompute the column mapping from the stored rows rather
        # than trusting the stored copy, so header-normalisation
        # improvements apply to previews created before a deploy.
        from solarpulse.standardization import suggest_mapping
        _cols = []
        for _row in original_rows:
            for _k in _row:
                if _k not in _cols:
                    _cols.append(_k)
        mapping = suggest_mapping(_cols) or json.loads(
            pending["mapping_json"])
        # Solar-or-not gate, enforced server-side (not just in the UI).
        # Recomputed deterministically from the stored preview so no
        # schema migration is needed and it cannot be spoofed.
        solar = solar_relevance(
            pending["detected_format"], original_rows,
            pending["text_preview"] or "", category=category,
            mapping=mapping)
        if solar["verdict"] == "not_solar":
            return jsonify(
                error="This does not look like solar data (score "
                      f"{solar['score']}/100), so it cannot be imported "
                      "into solar analytics. Clear the file and upload "
                      "solar data instead.",
                solar=solar), 422
        if solar["requires_acknowledgement"] and \
                payload.get("solar_acknowledged") is not True:
            return jsonify(
                error="This data is only possibly solar (score "
                      f"{solar['score']}/100). Tick 'I confirm this is "
                      "solar data' to proceed.",
                solar=solar), 422
        if category in (FileCategory.SOLAR_PANEL_PHOTOGRAPH,
                        FileCategory.UNSUPPORTED_OR_UNRELATED):
            return jsonify(
                error="This file cannot enter analytics: "
                      + pending["classification_reason"]), 422
        rows = original_rows
        if edited_rows:
            rows = list(original_rows)
            for index, edited in enumerate(edited_rows[:len(rows)]):
                if isinstance(edited, dict):
                    rows[index] = edited
        # Re-run the real verification gate server-side.
        from solarpulse.models import DetectionResult, ImportResult
        result = ImportResult(
            filename=pending["filename"],
            detection=DetectionResult(
                filename=pending["filename"], extension="",
                detected_format=pending["detected_format"],
                mime_guess="", size_bytes=0,
                content_matches_extension=True),
            category=category,
            classification_reason=pending["classification_reason"],
            rows=original_rows, suggested_mapping=mapping)
        try:
            standardised, report = verify_and_standardise(
                result, edited_rows=rows, mapping=mapping,
                user_confirmed=True)
        except ValueError as exc:
            return jsonify(error=str(exc)), 422
        if not report.is_importable:
            return jsonify(
                error="Validation failed: " + report.summary(),
                validation=report.to_dict()), 422
        import_result = conn.execute(insert(dbmod.imports).values(
            user_id=g.user["id"], filename=pending["filename"],
            detected_format=pending["detected_format"],
            category=pending["category"], status="imported",
            row_count=len(standardised),
            validation_summary=report.summary(),
            created_at=dbmod.utcnow()))
        import_id = import_result.inserted_primary_key[0]
        # Bulk insert in ONE executemany round-trip per chunk. The old
        # per-row execute() meant thousands of sequential queries to a
        # remote DB (Neon), which is what made large imports crawl.
        bulk = []
        for row in standardised:
            values = {"user_id": g.user["id"], "import_id": import_id,
                      "timestamp": row.get("timestamp")}
            extra = {}
            for key, value in row.items():
                if key in dbmod.NUMERIC_READING_FIELDS:
                    values[key] = value
                elif key != "timestamp":
                    extra[key] = value
            for field in dbmod.NUMERIC_READING_FIELDS:
                values.setdefault(field, None)
            values["extra_json"] = json.dumps(extra, default=str)
            bulk.append(values)
        for start in range(0, len(bulk), 1000):
            conn.execute(insert(dbmod.readings), bulk[start:start + 1000])
        conn.execute(delete(dbmod.pending_imports).where(
            dbmod.pending_imports.c.id == pending_id))
    return jsonify(ok=True, verified=True, import_id=import_id,
                   rows_imported=len(standardised), solar=solar,
                   validation=report.to_dict())


def _user_readings(conn, user_id: int,
                   include_extra: bool = False) -> list[dict]:
    rows = conn.execute(
        select(dbmod.readings)
        .where(dbmod.readings.c.user_id == user_id)
        .order_by(dbmod.readings.c.timestamp, dbmod.readings.c.id)
    ).mappings().all()
    out = []
    for row in rows:
        item = {"timestamp": row["timestamp"]}
        for field in dbmod.NUMERIC_READING_FIELDS:
            item[field] = row[field]
        if include_extra:
            try:
                item["extra"] = json.loads(row["extra_json"] or "{}")
            except (ValueError, TypeError):
                item["extra"] = {}
        out.append(item)
    return out


@bp.route("/api/analytics")
@login_required_api
def api_analytics():
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"])
    series = [{"timestamp": r["timestamp"], "power_w": r["power_w"],
               "irradiance_w_m2": r["irradiance_w_m2"]}
              for r in rows if r["power_w"] is not None][-200:]
    return jsonify(
        summary=summarise(rows),
        daily_energy=daily_energy(rows),
        correlation_irradiance_power=correlation(
            rows, "irradiance_w_m2", "power_w"),
        prediction=predict_power(rows),
        series=series,
    )


@bp.route("/api/history")
@login_required_api
def api_history():
    with _engine().connect() as conn:
        rows = conn.execute(
            select(dbmod.imports)
            .where(dbmod.imports.c.user_id == g.user["id"])
            .order_by(dbmod.imports.c.id.desc()).limit(50)
        ).mappings().all()
    return jsonify(imports=[{
        "id": r["id"], "filename": r["filename"],
        "detected_format": r["detected_format"],
        "category": r["category"], "status": r["status"],
        "row_count": r["row_count"],
        "validation_summary": r["validation_summary"],
        "created_at": r["created_at"].isoformat()
        if r["created_at"] else None,
    } for r in rows])


# ----------------------------------------------------------------------
# Delete data, downloads, AI insights / help
# ----------------------------------------------------------------------
@bp.route("/api/imports/<int:import_id>", methods=["DELETE"])
@login_required_api
def api_delete_import(import_id: int):
    with _engine().begin() as conn:
        owned = conn.execute(
            select(dbmod.imports.c.id).where(
                dbmod.imports.c.id == import_id,
                dbmod.imports.c.user_id == g.user["id"])).first()
        if owned is None:
            return jsonify(error="Import not found."), 404
        deleted = conn.execute(delete(dbmod.readings).where(
            dbmod.readings.c.import_id == import_id,
            dbmod.readings.c.user_id == g.user["id"])).rowcount
        conn.execute(delete(dbmod.imports).where(
            dbmod.imports.c.id == import_id,
            dbmod.imports.c.user_id == g.user["id"]))
    return jsonify(ok=True, import_id=import_id,
                   readings_deleted=deleted or 0)


@bp.route("/api/my-data", methods=["DELETE"])
@login_required_api
def api_delete_all_data():
    payload = request.get_json(silent=True) or {}
    if payload.get("confirm") != "DELETE":
        return jsonify(
            error="Please confirm deletion of all your imported data."
        ), 400
    with _engine().begin() as conn:
        readings_deleted = conn.execute(delete(dbmod.readings).where(
            dbmod.readings.c.user_id == g.user["id"])).rowcount
        imports_deleted = conn.execute(delete(dbmod.imports).where(
            dbmod.imports.c.user_id == g.user["id"])).rowcount
        conn.execute(delete(dbmod.pending_imports).where(
            dbmod.pending_imports.c.user_id == g.user["id"]))
        conn.execute(delete(dbmod.alert_dismissals).where(
            dbmod.alert_dismissals.c.user_id == g.user["id"]))
        conn.execute(delete(dbmod.photo_analyses).where(
            dbmod.photo_analyses.c.user_id == g.user["id"]))
    return jsonify(ok=True, imports_deleted=imports_deleted or 0,
                   readings_deleted=readings_deleted or 0)


def _download_response(rows, fmt, base_name, title):
    try:
        data, ext, ctype = export_rows(rows, fmt, title=title)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except Exception:
        current_app.logger.exception("Export failed")
        return jsonify(error="Download could not be generated. "
                             "Try another format."), 500
    response = Response(data, content_type=ctype)
    response.headers["Content-Disposition"] = (
        f'attachment; filename="{safe_filename(base_name, ext)}"')
    return response


def _reading_export_rows(conn, user_id, import_id=None):
    query = (select(dbmod.readings)
             .where(dbmod.readings.c.user_id == user_id)
             .order_by(dbmod.readings.c.timestamp, dbmod.readings.c.id))
    if import_id is not None:
        query = query.where(dbmod.readings.c.import_id == import_id)
    out = []
    for row in conn.execute(query).mappings().all():
        item = {"timestamp": row["timestamp"]}
        for field in dbmod.NUMERIC_READING_FIELDS:
            item[field] = row[field]
        try:
            extra = json.loads(row["extra_json"] or "{}")
        except (ValueError, TypeError):
            extra = {}
        for key, value in extra.items():
            item.setdefault(key, value)
        out.append(item)
    return out


@bp.route("/api/imports/<pending_id>/download")
@login_required_api
def api_download_preview(pending_id: str):
    fmt = normalise_format(request.args.get("format", "csv"))
    if fmt is None:
        return jsonify(error="Unsupported download format."), 400
    with _engine().connect() as conn:
        pending = conn.execute(
            select(dbmod.pending_imports).where(
                dbmod.pending_imports.c.id == pending_id,
                dbmod.pending_imports.c.user_id == g.user["id"])
        ).mappings().first()
    if pending is None:
        return jsonify(error="Import preview not found or expired."), 404
    rows = json.loads(pending["rows_json"])
    return _download_response(
        rows, fmt, pending["filename"],
        f"Extracted data from {pending['filename']} "
        "(unverified preview)")


@bp.route("/api/imports/<int:import_id>/download")
@login_required_api
def api_download_import(import_id: int):
    fmt = normalise_format(request.args.get("format", "csv"))
    if fmt is None:
        return jsonify(error="Unsupported download format."), 400
    with _engine().connect() as conn:
        owned = conn.execute(
            select(dbmod.imports).where(
                dbmod.imports.c.id == import_id,
                dbmod.imports.c.user_id == g.user["id"])
        ).mappings().first()
        if owned is None:
            return jsonify(error="Import not found."), 404
        rows = _reading_export_rows(conn, g.user["id"], import_id)
    return _download_response(
        rows, fmt, owned["filename"],
        f"Verified readings from {owned['filename']}")


@bp.route("/api/my-data/download")
@login_required_api
def api_download_all():
    fmt = normalise_format(request.args.get("format", "csv"))
    if fmt is None:
        return jsonify(error="Unsupported download format."), 400
    with _engine().connect() as conn:
        rows = _reading_export_rows(conn, g.user["id"])
    return _download_response(rows, fmt, "solarpulse-my-data",
                              "All my verified SolarPulse readings")


@bp.route("/api/insights")
@login_required_api
def api_insights():
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
    result = build_insights(rows)
    # Optional LLM rephrasing of aggregate stats only; built-in
    # insights remain the fallback and the source of every number.
    if rows and (_cfg("OPENAI_API_KEY") or _cfg("GEMINI_API_KEY")):
        summary = summarise(rows)
        text = maybe_llm_summary(
            {"row_count": result["row_count"], "fields": summary["fields"],
             "insights": [i["body"] for i in result["insights"]]},
            openai_key=_cfg("OPENAI_API_KEY"),
            gemini_key=_cfg("GEMINI_API_KEY"))
        if text:
            result["ai_summary"] = text
            result["source"] = "built-in + AI summary"
    result["note"] = ("Generated only from your verified imported "
                      "data. Missing values are never invented.")
    return jsonify(result)


@bp.route("/api/help", methods=["POST"])
@login_required_api
def api_help():
    """AI Assistant chat: answers from the user's own verified data,
    site help and solar basics. Built-in engine by default; an LLM
    key, if configured, only rephrases aggregate stats (see
    /api/insights) and is never claimed when not used."""
    if _rate_limited(f"help:{g.user['id']}", 60, 600):
        return jsonify(error="Too many questions. Please wait a "
                             "minute and try again."), 429
    payload = request.get_json(silent=True) or {}
    question = str(payload.get("question", ""))[:500]
    if not question.strip():
        return jsonify(error="Please type a question."), 400
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
        dismissed = _dismissed_alert_keys(conn, g.user["id"])
    active_alerts = [a for a in build_alerts(rows)
                     if a["key"] not in dismissed]
    result = answer_question(question, rows, model=train_model(rows),
                             alerts=active_alerts)
    result["assistant"] = "Built-in AI assistant"
    result["note"] = ("Answers use only your verified imported data; "
                      "missing values are never invented.")
    return jsonify(result)


# ----------------------------------------------------------------------
# Charts, ML prediction, alerts, reports
# ----------------------------------------------------------------------
@bp.route("/api/charts")
@login_required_api
def api_charts():
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
    return jsonify(build_charts(rows))


@bp.route("/api/predict/model")
@login_required_api
def api_predict_model():
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
    return jsonify(public_model(train_model(rows)))


@bp.route("/api/predict", methods=["POST"])
@login_required_api
def api_predict():
    if _rate_limited(f"predict:{g.user['id']}", 120, 600):
        return jsonify(error="Too many predictions. Please wait a "
                             "minute and try again."), 429
    payload = request.get_json(silent=True) or {}
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
    model = train_model(rows)
    if not model.get("ok"):
        return jsonify(error=model["message"], model=public_model(model)), 422
    try:
        result = predict_with_model(model, payload)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    result["ok"] = True
    return jsonify(result)


def _dismissed_alert_keys(conn, user_id: int) -> set:
    return {row[0] for row in conn.execute(
        select(dbmod.alert_dismissals.c.alert_key).where(
            dbmod.alert_dismissals.c.user_id == user_id))}


@bp.route("/api/alerts")
@login_required_api
def api_alerts():
    include_dismissed = request.args.get("include_dismissed") in (
        "1", "true", "yes")
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
        dismissed = _dismissed_alert_keys(conn, g.user["id"])
    alerts = build_alerts(rows)
    for alert in alerts:
        alert["dismissed"] = alert["key"] in dismissed
    active = [a for a in alerts if not a["dismissed"]]
    counts = {"active": len(active),
              "dismissed": len(alerts) - len(active),
              "total": len(alerts),
              "critical": sum(1 for a in active
                              if a["severity"] == "critical"),
              "warning": sum(1 for a in active
                             if a["severity"] == "warning"),
              "info": sum(1 for a in active
                          if a["severity"] == "info")}
    return jsonify(
        alerts=alerts if include_dismissed else active,
        counts=counts, row_count=len(rows),
        note="Alerts are computed only from your verified imported "
             "readings. Dismissed alerts stay hidden for your "
             "account until restored.")


@bp.route("/api/alerts/dismiss", methods=["POST"])
@login_required_api
def api_dismiss_alert():
    payload = request.get_json(silent=True) or {}
    key = str(payload.get("key", "")).strip()
    if not key:
        return jsonify(error="Please specify which alert to dismiss."), 400
    with _engine().begin() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
        # Only real, currently-computed alerts for THIS user can be
        # dismissed — a made-up or other user's key is a 404.
        if key not in {a["key"] for a in build_alerts(rows)}:
            return jsonify(error="Alert not found."), 404
        if key not in _dismissed_alert_keys(conn, g.user["id"]):
            conn.execute(insert(dbmod.alert_dismissals).values(
                user_id=g.user["id"], alert_key=key,
                dismissed_at=dbmod.utcnow()))
    return jsonify(ok=True, dismissed=key)


@bp.route("/api/alerts/restore-all", methods=["POST"])
@login_required_api
def api_restore_alerts():
    with _engine().begin() as conn:
        restored = conn.execute(delete(dbmod.alert_dismissals).where(
            dbmod.alert_dismissals.c.user_id == g.user["id"])).rowcount
    return jsonify(ok=True, restored=restored or 0)


@bp.route("/api/report")
@login_required_api
def api_report():
    fmt = (request.args.get("format", "pdf") or "pdf").strip().lower()
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
        dismissed = _dismissed_alert_keys(conn, g.user["id"])
    active_alerts = [a for a in build_alerts(rows)
                     if a["key"] not in dismissed]
    try:
        data, ext, ctype = build_report(
            rows, g.user, active_alerts, fmt, model=train_model(rows))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except Exception:
        current_app.logger.exception("Report generation failed")
        return jsonify(error="Report could not be generated. "
                             "Try another format."), 500
    response = Response(data, content_type=ctype)
    response.headers["Content-Disposition"] = (
        f'attachment; filename="solarpulse-report.{ext}"')
    return response


# ----------------------------------------------------------------------
# Innovative features: Solar Twin, impact, health, map, leaderboard,
# recommendations, weather forecast, panel photo analysis.
# All computed from the signed-in user's verified readings only.
# ----------------------------------------------------------------------
def _user_settings(conn, user_id: int) -> dict:
    row = conn.execute(
        select(dbmod.user_settings).where(
            dbmod.user_settings.c.user_id == user_id)
    ).mappings().first()
    if row is None:
        return {"tariff_inr_per_kwh": DEFAULT_TARIFF_INR_PER_KWH,
                "co2_kg_per_kwh": DEFAULT_CO2_KG_PER_KWH}
    return {"tariff_inr_per_kwh": float(row["tariff_inr_per_kwh"]),
            "co2_kg_per_kwh": float(row["co2_kg_per_kwh"])}


@bp.route("/api/settings", methods=["GET", "POST"])
@login_required_api
def api_settings():
    if request.method == "GET":
        with _engine().connect() as conn:
            return jsonify(settings=_user_settings(conn, g.user["id"]))
    payload = request.get_json(silent=True) or {}
    try:
        tariff = float(payload.get("tariff_inr_per_kwh"))
        co2 = float(payload.get("co2_kg_per_kwh"))
    except (TypeError, ValueError):
        return jsonify(error="Tariff and CO2 factor must be numbers."), 400
    if not 0 <= tariff <= 100:
        return jsonify(error="Tariff must be between ₹0 and "
                             "₹100 per kWh."), 400
    if not 0 <= co2 <= 5:
        return jsonify(error="CO2 factor must be between 0 and "
                             "5 kg per kWh."), 400
    with _engine().begin() as conn:
        existing = conn.execute(
            select(dbmod.user_settings.c.user_id).where(
                dbmod.user_settings.c.user_id == g.user["id"])).first()
        values = {"tariff_inr_per_kwh": tariff,
                  "co2_kg_per_kwh": co2,
                  "updated_at": dbmod.utcnow()}
        if existing is None:
            conn.execute(insert(dbmod.user_settings).values(
                user_id=g.user["id"], **values))
        else:
            conn.execute(update(dbmod.user_settings).where(
                dbmod.user_settings.c.user_id == g.user["id"]
            ).values(**values))
    return jsonify(ok=True, settings={
        "tariff_inr_per_kwh": tariff, "co2_kg_per_kwh": co2})


@bp.route("/api/simulate", methods=["POST"])
@login_required_api
def api_simulate():
    if _rate_limited(f"simulate:{g.user['id']}", 240, 600):
        return jsonify(error="Too many simulations. Please wait a "
                             "minute and try again."), 429
    payload = request.get_json(silent=True) or {}
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
        settings = _user_settings(conn, g.user["id"])
    try:
        result = simulate(rows, payload,
                          tariff=settings["tariff_inr_per_kwh"])
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(result)


@bp.route("/api/impact")
@login_required_api
def api_impact():
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
        settings = _user_settings(conn, g.user["id"])
    return jsonify(impact(rows,
                          tariff=settings["tariff_inr_per_kwh"],
                          co2_factor=settings["co2_kg_per_kwh"]))


@bp.route("/api/health-scores")
@login_required_api
def api_health_scores():
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
    return jsonify(health_scores(rows))


@bp.route("/api/map")
@login_required_api
def api_map():
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
    return jsonify(map_data(rows))


@bp.route("/api/leaderboard")
@login_required_api
def api_leaderboard():
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
    return jsonify(leaderboard(rows))


@bp.route("/api/recommendations")
@login_required_api
def api_recommendations():
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
        settings = _user_settings(conn, g.user["id"])
    return jsonify(recommendations(
        rows, tariff=settings["tariff_inr_per_kwh"]))


@bp.route("/api/forecast")
@login_required_api
def api_forecast():
    if _rate_limited(f"forecast:{g.user['id']}", 60, 600):
        return jsonify(error="Too many forecast requests. Please "
                             "wait a minute and try again."), 429
    city = (request.args.get("city") or "").strip()[:60] or None
    with _engine().connect() as conn:
        rows = _user_readings(conn, g.user["id"], include_extra=True)
    return jsonify(build_forecast(rows, city=city))


@bp.route("/api/photo-analysis", methods=["GET", "POST"])
@login_required_api
def api_photo_analysis():
    if request.method == "GET":
        with _engine().connect() as conn:
            rows = conn.execute(
                select(dbmod.photo_analyses).where(
                    dbmod.photo_analyses.c.user_id == g.user["id"])
                .order_by(dbmod.photo_analyses.c.id.desc()).limit(20)
            ).mappings().all()
        history = []
        for row in rows:
            try:
                result = json.loads(row["result_json"] or "{}")
            except (ValueError, TypeError):
                result = {}
            history.append({
                "id": row["id"], "plant": row["plant"],
                "filename": row["filename"],
                "created_at": row["created_at"].isoformat()
                if row["created_at"] else None,
                "result": result})
        return jsonify(history=history,
                       note="Only analysis results are stored — "
                            "your photos themselves are never saved.")
    if _rate_limited(f"photo:{g.user['id']}", 60, 600):
        return jsonify(error="Too many photo analyses. Please wait "
                             "a minute and try again."), 429
    uploaded = request.files.get("photo")
    if uploaded is None or not uploaded.filename:
        return jsonify(error="Please choose a panel photo."), 400
    plant = (request.form.get("plant") or "").strip()[:80]
    try:
        result = analyse_photo(uploaded.read(), plant=plant)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    with _engine().begin() as conn:
        conn.execute(insert(dbmod.photo_analyses).values(
            user_id=g.user["id"], plant=plant,
            filename=uploaded.filename[:255],
            result_json=json.dumps(result),
            created_at=dbmod.utcnow()))
    return jsonify(result)
