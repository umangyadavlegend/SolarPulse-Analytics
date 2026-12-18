"""End-to-end tests for the real-auth web application.

A fake mailer is injected ONLY in tests to capture OTP codes the way a
user's inbox would. Production code always uses real SMTP (or returns
503 when SMTP is not configured) and never exposes codes via the API.
"""
from __future__ import annotations

import io
import os
import re
import sys
import tempfile
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from webapp import create_app          # noqa: E402
from webapp import db as dbmod         # noqa: E402
from sqlalchemy import select, update  # noqa: E402


class FakeMailer:
    configured = True

    def __init__(self):
        self.sent = []  # (email, code, purpose)

    def send_otp(self, to_email, code, purpose):
        self.sent.append((to_email, code, purpose))

    def last_code(self, email, purpose):
        for to_email, code, kind in reversed(self.sent):
            if to_email == email and kind == purpose:
                return code
        raise AssertionError(f"no {purpose} OTP sent to {email}")


class UnconfiguredMailer:
    configured = False

    def send_otp(self, to_email, code, purpose):  # pragma: no cover
        raise AssertionError("must not be called when unconfigured")


def csrf_from(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "csrf token not found in page"
    return match.group(1)


class WebAppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mailer = FakeMailer()
        self.app = create_app(
            overrides={
                "TESTING": True,
                "SECRET_KEY": "test-secret-key",
                "DATABASE_URL": f"sqlite:///{self.tmp.name}/test.db",
                "OTP_RESEND_COOLDOWN_SECONDS": 0,
            },
            mailer=self.mailer,
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    # -- helpers ------------------------------------------------------
    def get_csrf(self, client, path):
        response = client.get(path)
        self.assertEqual(response.status_code, 200)
        return csrf_from(response.get_data(as_text=True))

    def register(self, client, name="Test User",
                 email="user@example.com", password="password123"):
        token = self.get_csrf(client, "/register")
        return client.post("/register", data={
            "csrf_token": token, "name": name, "email": email,
            "password": password, "confirm_password": password,
        })

    def verify(self, client, email, code):
        token = self.get_csrf(client, f"/verify?email={email}")
        return client.post("/verify", data={
            "csrf_token": token, "email": email, "code": code})

    def login(self, client, email="user@example.com",
              password="password123"):
        token = self.get_csrf(client, "/login")
        return client.post("/login", data={
            "csrf_token": token, "email": email, "password": password})

    def register_and_verify(self, client, email="user@example.com",
                            password="password123", name="Test User"):
        response = self.register(client, name=name, email=email,
                                 password=password)
        self.assertEqual(response.status_code, 302)
        code = self.mailer.last_code(email, "register")
        response = self.verify(client, email, code)
        self.assertEqual(response.status_code, 302)

    def csrf_cookie(self, client):
        cookie = client.get_cookie("solarpulse_csrf")
        self.assertIsNotNone(cookie)
        return cookie.value

    # -- auth flow ----------------------------------------------------
    def test_full_auth_flow(self):
        response = self.register(self.client)
        self.assertEqual(response.status_code, 302)
        code = self.mailer.last_code("user@example.com", "register")
        # OTP must never appear in any HTTP response.
        self.assertNotIn(code, response.get_data(as_text=True))

        # Unverified login is blocked.
        response = self.login(self.client)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/verify", response.headers["Location"])

        # Wrong OTP rejected.
        wrong = "000000" if code != "000000" else "111111"
        response = self.verify(self.client, "user@example.com", wrong)
        self.assertEqual(response.status_code, 400)

        # Correct OTP verifies.
        response = self.verify(self.client, "user@example.com", code)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

        # Login, /api/me, dashboard, logout.
        response = self.login(self.client)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/dashboard", response.headers["Location"])
        me = self.client.get("/api/me")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.get_json()["user"]["email"],
                         "user@example.com")
        self.assertEqual(self.client.get("/dashboard").status_code, 200)

        token = self.csrf_cookie(self.client)
        response = self.client.post(
            "/logout", data={"csrf_token": token})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/api/me").status_code, 401)
        self.assertEqual(self.client.get("/dashboard").status_code, 302)

    def test_duplicate_and_weak_password(self):
        self.register_and_verify(self.client)
        other = self.app.test_client()
        response = self.register(other)  # same email, verified
        self.assertEqual(response.status_code, 409)
        response = self.register(other, email="new@example.com",
                                 password="short")
        self.assertEqual(response.status_code, 400)
        response = self.register(other, email="new@example.com",
                                 password="onlyletters")
        self.assertEqual(response.status_code, 400)

    def test_expired_otp(self):
        self.register(self.client)
        code = self.mailer.last_code("user@example.com", "register")
        engine = self.app.extensions["db_engine"]
        with engine.begin() as conn:
            conn.execute(update(dbmod.otp_codes).values(
                expires_at=dbmod.utcnow() - timedelta(minutes=1)))
        response = self.verify(self.client, "user@example.com", code)
        self.assertEqual(response.status_code, 400)
        self.assertIn("expired", response.get_data(as_text=True))

    def test_forgot_and_reset_password(self):
        self.register_and_verify(self.client)
        self.login(self.client)
        self.assertEqual(self.client.get("/api/me").status_code, 200)

        other = self.app.test_client()
        token = self.get_csrf(other, "/forgot-password")
        response = other.post("/forgot-password", data={
            "csrf_token": token, "email": "user@example.com"})
        self.assertEqual(response.status_code, 302)
        code = self.mailer.last_code("user@example.com", "reset")

        token = self.get_csrf(other, "/reset-password?email=user@example.com")
        response = other.post("/reset-password", data={
            "csrf_token": token, "email": "user@example.com",
            "code": code, "password": "newpassword456",
            "confirm_password": "newpassword456"})
        self.assertEqual(response.status_code, 302)

        # Old session invalidated; old password rejected; new works.
        self.assertEqual(self.client.get("/api/me").status_code, 401)
        self.assertEqual(self.login(other).status_code, 401)
        response = self.login(other, password="newpassword456")
        self.assertEqual(response.status_code, 302)

    def test_forgot_unknown_email_is_generic(self):
        token = self.get_csrf(self.client, "/forgot-password")
        response = self.client.post("/forgot-password", data={
            "csrf_token": token, "email": "nobody@example.com"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.mailer.sent, [])

    def test_smtp_not_configured_returns_503(self):
        app = create_app(
            overrides={"TESTING": True, "SECRET_KEY": "x",
                       "DATABASE_URL": f"sqlite:///{self.tmp.name}/b.db"},
            mailer=UnconfiguredMailer())
        client = app.test_client()
        token = self.get_csrf(client, "/register")
        response = client.post("/register", data={
            "csrf_token": token, "name": "Test User",
            "email": "user@example.com", "password": "password123",
            "confirm_password": "password123"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("not configured",
                      response.get_data(as_text=True))

    def test_unauthenticated_api_blocked(self):
        self.assertEqual(self.client.get("/api/me").status_code, 401)
        self.assertEqual(self.client.get("/api/analytics").status_code, 401)
        self.assertEqual(self.client.get("/api/history").status_code, 401)
        token = self.get_csrf(self.client, "/login")
        response = self.client.post(
            "/api/imports/upload",
            data={"file": (io.BytesIO(b"a,b\n1,2\n"), "x.csv")},
            headers={"X-CSRF-Token": token},
            content_type="multipart/form-data")
        self.assertEqual(response.status_code, 401)

    def test_csrf_required(self):
        response = self.client.post("/login", data={
            "email": "user@example.com", "password": "password123"})
        self.assertEqual(response.status_code, 400)

    # -- imports / analytics / isolation ------------------------------
    def test_upload_confirm_analytics_and_isolation(self):
        self.register_and_verify(self.client)
        self.login(self.client)
        sample = os.path.join(os.path.dirname(__file__), "..",
                              "sample_data", "solar_readings.csv")
        with open(sample, "rb") as fh:
            payload = fh.read()
        response = self.client.post(
            "/api/imports/upload",
            data={"file": (io.BytesIO(payload), "solar_readings.csv")},
            headers={"X-CSRF-Token": self.csrf_cookie(self.client)},
            content_type="multipart/form-data")
        self.assertEqual(response.status_code, 200)
        preview = response.get_json()
        self.assertEqual(preview["total_rows"], 24)
        self.assertTrue(preview["importable"])

        # Confirmation gate: no explicit confirmation, no import.
        response = self.client.post(
            f"/api/imports/{preview['pending_id']}/confirm",
            json={"rows": preview["rows"]},
            headers={"X-CSRF-Token": self.csrf_cookie(self.client)})
        self.assertEqual(response.status_code, 400)

        response = self.client.post(
            f"/api/imports/{preview['pending_id']}/confirm",
            json={"user_confirmed": True, "rows": preview["rows"]},
            headers={"X-CSRF-Token": self.csrf_cookie(self.client)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["rows_imported"], 24)

        analytics = self.client.get("/api/analytics").get_json()
        self.assertEqual(analytics["summary"]["row_count"], 24)
        self.assertAlmostEqual(
            analytics["summary"]["fields"]["power_w"]["max"], 779.0)
        history = self.client.get("/api/history").get_json()
        self.assertEqual(len(history["imports"]), 1)

        # Second user sees none of the first user's data.
        second = self.app.test_client()
        self.register_and_verify(second, email="second@example.com",
                                 name="Second User")
        self.login(second, email="second@example.com")
        analytics2 = second.get("/api/analytics").get_json()
        self.assertEqual(analytics2["summary"]["row_count"], 0)
        self.assertEqual(
            second.get("/api/history").get_json()["imports"], [])


class BrevoMailerTestCase(unittest.TestCase):
    """Brevo HTTPS API mailer (Render free tier blocks SMTP ports)."""

    def test_brevo_send_otp_payload_and_headers(self):
        import json as _json
        from unittest import mock
        from webapp.mailer import BrevoApiMailer

        captured = {}

        class FakeResponse:
            status = 201

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def fake_urlopen(request, timeout=None):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["payload"] = _json.loads(
                request.data.decode("utf-8"))
            return FakeResponse()

        mailer = BrevoApiMailer(
            api_key="xkeysib-test", sender="sender@example.com")
        with mock.patch(
                "webapp.mailer.urllib.request.urlopen", fake_urlopen):
            mailer.send_otp("user@example.com", "123456", "register")
        self.assertEqual(
            captured["url"], "https://api.brevo.com/v3/smtp/email")
        headers = {k.lower(): v for k, v in captured["headers"].items()}
        self.assertEqual(headers["api-key"], "xkeysib-test")
        self.assertEqual(
            captured["payload"]["sender"]["email"],
            "sender@example.com")
        self.assertEqual(
            captured["payload"]["to"][0]["email"], "user@example.com")
        self.assertIn("123456", captured["payload"]["textContent"])

    def test_brevo_unconfigured_raises(self):
        from webapp.mailer import BrevoApiMailer, EmailNotConfigured
        mailer = BrevoApiMailer(api_key="", sender="")
        with self.assertRaises(EmailNotConfigured):
            mailer.send_otp("user@example.com", "123456", "register")


if __name__ == "__main__":
    unittest.main()
