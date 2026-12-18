"""SolarPulse Analytics web application factory.

Real authentication (register + email OTP verification, login,
forgot/reset password via OTP), DB-backed sessions, and the
authenticated Universal Multimodal Data Import dashboard.
"""
from __future__ import annotations

import logging
import os
import sys

from flask import Flask, g, jsonify, render_template, request

# Make the existing src/solarpulse pipeline importable.
_SRC = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from .config import load_config          # noqa: E402
from .db import make_engine              # noqa: E402
from .mailer import BrevoApiMailer, DevLogMailer, SmtpMailer  # noqa: E402
from .routes import CSRF_COOKIE, bp, check_csrf, csrf_token, load_current_user  # noqa: E402

logger = logging.getLogger("solarpulse.webapp")


def create_app(overrides: dict | None = None, mailer=None) -> Flask:
    app = Flask(__name__)
    config = load_config(overrides)
    app.config.update(config)
    if not config["SECRET_KEY_FROM_ENV"] and not config["TESTING"]:
        logger.warning(
            "SECRET_KEY is not set; using an ephemeral key. "
            "Sessions will invalidate on restart. Set SECRET_KEY "
            "in production.")

    app.extensions["db_engine"] = make_engine(config["DATABASE_URL"])
    if mailer is not None:
        app.extensions["mailer"] = mailer
    elif config["DEV_OTP_LOG"]:
        logger.warning(
            "SOLARPULSE_DEV_OTP_LOG=1: OTP codes will be logged to the "
            "server console (local development only).")
        app.extensions["mailer"] = DevLogMailer()
    elif config["BREVO_API_KEY"]:
        app.extensions["mailer"] = BrevoApiMailer(
            api_key=config["BREVO_API_KEY"],
            sender=config["EMAIL_FROM"] or config["SMTP_FROM"],
            sender_name=config["EMAIL_FROM_NAME"])
    else:
        app.extensions["mailer"] = SmtpMailer(
            host=config["SMTP_HOST"], port=config["SMTP_PORT"],
            username=config["SMTP_USERNAME"],
            password=config["SMTP_PASSWORD"],
            sender=config["SMTP_FROM"], use_tls=config["SMTP_TLS"])

    app.register_blueprint(bp)

    @app.before_request
    def _before():
        load_current_user()
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if not check_csrf():
                if request.path.startswith("/api/"):
                    return jsonify(
                        error="Security check failed. "
                              "Please reload the page and try again."), 400
                return render_template(
                    "error.html", code=400,
                    message="Security check failed. Please go back, "
                            "reload the page and try again."), 400
        return None

    @app.after_request
    def _after(response):
        if not request.cookies.get(CSRF_COOKIE):
            response.set_cookie(
                CSRF_COOKIE, csrf_token(), httponly=False,
                samesite="Lax", secure=config["COOKIE_SECURE"], path="/")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; "
            "style-src 'self'; script-src 'self'; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'none'")
        if config["COOKIE_SECURE"]:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains")
        return response

    @app.context_processor
    def _context():
        return {"csrf_token": csrf_token, "current_user": g.get("user")}

    @app.errorhandler(404)
    def _not_found(_error):
        if request.path.startswith("/api/"):
            return jsonify(error="Not found."), 404
        return render_template("error.html", code=404,
                               message="Page not found."), 404

    @app.errorhandler(413)
    def _too_large(_error):
        limit = config["MAX_UPLOAD_MB"]
        if request.path.startswith("/api/"):
            return jsonify(
                error=f"File is too large. Maximum upload size "
                      f"is {limit:g} MB."), 413
        return render_template(
            "error.html", code=413,
            message=f"File is too large. Maximum upload size "
                    f"is {limit:g} MB."), 413

    @app.errorhandler(500)
    def _server_error(_error):
        logger.exception("Unhandled server error")
        if request.path.startswith("/api/"):
            return jsonify(error="Something went wrong. "
                                 "Please try again."), 500
        return render_template(
            "error.html", code=500,
            message="Something went wrong. Please try again."), 500

    return app
