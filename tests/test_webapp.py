"""End-to-end tests for the real-auth web application.

A fake mailer is injected ONLY in tests to capture OTP codes the way a
user's inbox would. Production code always uses real SMTP (or returns
503 when SMTP is not configured) and never exposes codes via the API.
"""
from __future__ import annotations

import io
import json
import time
import os
import re
import sys
import tempfile
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from webapp import create_app          # noqa: E402
from webapp import routes as routesmod  # noqa: E402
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
        routesmod._rate_buckets.clear()  # isolate tests from rate limits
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


    # -- helpers for upgrade tests ------------------------------------
    def login_user(self, client, email="user@example.com",
                   password="password123", name="Test User"):
        self.register_and_verify(client, email=email, password=password,
                                 name=name)
        response = self.login(client, email=email, password=password)
        self.assertEqual(response.status_code, 302)

    def upload_csv(self, client, payload: bytes, filename="data.csv"):
        response = client.post(
            "/api/imports/upload",
            data={"file": (io.BytesIO(payload), filename)},
            headers={"X-CSRF-Token": self.csrf_cookie(client)},
            content_type="multipart/form-data")
        self.assertEqual(response.status_code, 200, response.data)
        return response.get_json()

    def confirm(self, client, pending_id, rows=None,
                solar_acknowledged=None):
        body = {"user_confirmed": True}
        if solar_acknowledged is not None:
            body["solar_acknowledged"] = solar_acknowledged
        if rows is not None:
            body["rows"] = rows
        return client.post(
            f"/api/imports/{pending_id}/confirm", json=body,
            headers={"X-CSRF-Token": self.csrf_cookie(client)})

    def import_sample(self, client):
        sample = os.path.join(os.path.dirname(__file__), "..",
                              "sample_data", "solar_readings.csv")
        with open(sample, "rb") as fh:
            preview = self.upload_csv(client, fh.read(),
                                      "solar_readings.csv")
        response = self.confirm(client, preview["pending_id"],
                                preview["rows"])
        self.assertEqual(response.status_code, 200, response.data)
        return preview, response.get_json()["import_id"]

    # -- auth flow ----------------------------------------------------
    FEATURE_PAGE_PATHS = (
        "/dashboard", "/import", "/analytics", "/alerts", "/prediction",
        "/forecast", "/twin", "/impact", "/panel-health", "/map",
        "/leaderboard", "/recommendations", "/photo", "/assistant",
        "/history",
    )

    def _all_pages_html(self, client):
        """Concatenated HTML of dashboard + every feature page."""
        parts = []
        for path in self.FEATURE_PAGE_PATHS:
            response = client.get(path)
            self.assertEqual(response.status_code, 200, path)
            parts.append(response.get_data(as_text=True))
        return "\n".join(parts)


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

    # -- upgrade: delete / export / faq / profile / insights ----------
    def test_delete_import_and_delete_all(self):
        self.login_user(self.client)
        _, import_id = self.import_sample(self.client)
        _, import_id2 = self.import_sample(self.client)
        self.assertEqual(
            self.client.get("/api/analytics").get_json()
            ["summary"]["row_count"], 48)

        # CSRF required.
        response = self.client.delete(f"/api/imports/{import_id}")
        self.assertEqual(response.status_code, 400)

        response = self.client.delete(
            f"/api/imports/{import_id}",
            headers={"X-CSRF-Token": self.csrf_cookie(self.client)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["readings_deleted"], 24)
        self.assertEqual(
            self.client.get("/api/analytics").get_json()
            ["summary"]["row_count"], 24)
        history = self.client.get("/api/history").get_json()["imports"]
        self.assertEqual([h["id"] for h in history], [import_id2])

        # Delete-all needs explicit confirmation.
        response = self.client.delete(
            "/api/my-data", json={},
            headers={"X-CSRF-Token": self.csrf_cookie(self.client)})
        self.assertEqual(response.status_code, 400)
        response = self.client.delete(
            "/api/my-data", json={"confirm": "DELETE"},
            headers={"X-CSRF-Token": self.csrf_cookie(self.client)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["imports_deleted"], 1)
        self.assertEqual(response.get_json()["readings_deleted"], 24)
        self.assertEqual(
            self.client.get("/api/analytics").get_json()
            ["summary"]["row_count"], 0)
        self.assertEqual(
            self.client.get("/api/history").get_json()["imports"], [])

    def test_delete_and_export_ownership(self):
        self.login_user(self.client)
        preview, import_id = self.import_sample(self.client)
        other = self.app.test_client()
        self.login_user(other, email="other@example.com", name="Other")
        token = self.csrf_cookie(other)
        self.assertEqual(other.delete(
            f"/api/imports/{import_id}",
            headers={"X-CSRF-Token": token}).status_code, 404)
        self.assertEqual(other.get(
            f"/api/imports/{import_id}/download?format=csv"
        ).status_code, 404)
        self.assertEqual(other.get(
            f"/api/imports/{preview['pending_id']}/download?format=csv"
        ).status_code, 404)
        # Owner data untouched; other delete-all does not affect owner.
        other.delete("/api/my-data", json={"confirm": "DELETE"},
                     headers={"X-CSRF-Token": token})
        self.assertEqual(
            self.client.get("/api/analytics").get_json()
            ["summary"]["row_count"], 24)
        # Unauthenticated blocked.
        anon = self.app.test_client()
        self.assertEqual(anon.get(
            f"/api/imports/{import_id}/download").status_code, 401)
        self.assertEqual(anon.get("/api/insights").status_code, 401)

    def test_export_formats_preview_and_imported(self):
        self.login_user(self.client)
        sample = os.path.join(os.path.dirname(__file__), "..",
                              "sample_data", "solar_readings.csv")
        with open(sample, "rb") as fh:
            preview = self.upload_csv(self.client, fh.read(),
                                      "solar_readings.csv")
        checks = {
            "csv": (b"timestamp", "text/csv"),
            "tsv": (b"timestamp\t", "tab-separated"),
            "json": (b'"power_w"', "application/json"),
            "xml": (b"<readings>", "application/xml"),
            "md": (b"| timestamp |", "text/markdown"),
            "txt": (b"timestamp", "text/plain"),
            "xlsx": (b"PK", "spreadsheetml"),
            "pdf": (b"%PDF", "application/pdf"),
        }
        for fmt, (needle, ctype) in checks.items():
            r = self.client.get(
                f"/api/imports/{preview['pending_id']}/download"
                f"?format={fmt}")
            self.assertEqual(r.status_code, 200, fmt)
            self.assertIn(needle, r.data, fmt)
            self.assertIn(ctype, r.headers["Content-Type"], fmt)
            self.assertIn("attachment",
                          r.headers["Content-Disposition"], fmt)
            self.assertIn(f".{fmt}", r.headers["Content-Disposition"])
        # JSON export parses and has all rows.
        data = json.loads(self.client.get(
            f"/api/imports/{preview['pending_id']}/download?format=json"
        ).data)
        self.assertEqual(len(data), 24)

        response = self.confirm(self.client, preview["pending_id"],
                                preview["rows"])
        import_id = response.get_json()["import_id"]
        for fmt, (needle, ctype) in checks.items():
            r = self.client.get(
                f"/api/imports/{import_id}/download?format={fmt}")
            self.assertEqual(r.status_code, 200, fmt)
            self.assertIn(needle, r.data, fmt)
        r = self.client.get("/api/my-data/download?format=csv")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"power_w", r.data)
        r = self.client.get(
            f"/api/imports/{import_id}/download?format=exe")
        self.assertEqual(r.status_code, 400)

    def test_faq_and_profile(self):
        # FAQ is public.
        r = self.client.get("/faq")
        self.assertEqual(r.status_code, 200)
        self.assertIn("panel photograph", r.get_data(as_text=True))
        # Profile requires login.
        self.assertEqual(self.client.get("/profile").status_code, 302)

        self.login_user(self.client)
        self.import_sample(self.client)
        r = self.client.get("/profile")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("user@example.com", html)
        self.assertIn("Member since", html)
        self.assertIn(">24<", html)  # verified readings count

        token = self.csrf_cookie(self.client)
        r = self.client.post("/profile", data={
            "csrf_token": token, "action": "update_name",
            "name": "Renamed User"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get("/api/me").get_json()
                         ["user"]["name"], "Renamed User")
        self.assertIn("Renamed User",
                      self.client.get("/dashboard").get_data(as_text=True))

        # Wrong current password rejected.
        r = self.client.post("/profile", data={
            "csrf_token": token, "action": "change_password",
            "current_password": "wrongpass1",
            "new_password": "newpassword789",
            "confirm_password": "newpassword789"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("incorrect",
                      self.client.get("/profile").get_data(as_text=True))
        # Correct change works; old password fails, new succeeds.
        r = self.client.post("/profile", data={
            "csrf_token": token, "action": "change_password",
            "current_password": "password123",
            "new_password": "newpassword789",
            "confirm_password": "newpassword789"})
        self.assertEqual(r.status_code, 302)
        other = self.app.test_client()
        self.assertEqual(self.login(other).status_code, 401)
        self.assertEqual(
            self.login(other, password="newpassword789").status_code, 302)

    def test_insights_and_help(self):
        self.login_user(self.client)
        empty = self.client.get("/api/insights").get_json()
        self.assertEqual(empty["row_count"], 0)
        self.assertIn("No data yet", empty["insights"][0]["title"])

        rows = ["timestamp,Location,irradiance_w_m2,power_w,energy_kwh"]
        for i in range(20):
            loc = "Alpha" if i % 2 == 0 else "Beta"
            power = 500 + i * 10 if loc == "Alpha" else 200 + i * 5
            rows.append(f"2026-01-{(i % 28) + 1:02d} 10:00:00,{loc},"
                        f"{600 + i},{power},1.5")
        preview = self.upload_csv(self.client,
                                  ("\n".join(rows) + "\n").encode())
        self.assertEqual(
            self.confirm(self.client, preview["pending_id"]).status_code,
            200)
        data = self.client.get("/api/insights").get_json()
        self.assertEqual(data["row_count"], 20)
        titles = [i["title"] for i in data["insights"]]
        self.assertIn("Peak power", titles)
        bodies = " ".join(i["body"] for i in data["insights"])
        self.assertIn("Alpha", bodies)  # best performer from extra_json
        self.assertIn("never invented", data["note"])

        token = self.csrf_cookie(self.client)
        r = self.client.post("/api/help",
                             json={"question": "how do I delete data?"},
                             headers={"X-CSRF-Token": token})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Delete", r.get_json()["answer"])
        r = self.client.post("/api/help", json={"question": "  "},
                             headers={"X-CSRF-Token": token})
        self.assertEqual(r.status_code, 400)

    def test_large_import_fast_and_complete(self):
        self.login_user(self.client)
        lines = ["timestamp,irradiance_w_m2,temperature_c,power_w,"
                 "energy_kwh"]
        for i in range(2000):
            lines.append(
                f"2026-01-{(i % 28) + 1:02d} {(i % 24):02d}:00:00,"
                f"{100 + i % 800},25.0,{50 + i % 700},0.5")
        payload = ("\n".join(lines) + "\n").encode()
        start = time.monotonic()
        preview = self.upload_csv(self.client, payload, "large.csv")
        self.assertEqual(preview["total_rows"], 2000)
        # Preview is capped for fast rendering...
        self.assertLessEqual(len(preview["rows"]), 100)
        self.assertTrue(preview["preview_truncated"])
        # ...but confirming with NO rows posted imports ALL rows.
        response = self.confirm(self.client, preview["pending_id"])
        elapsed = time.monotonic() - start
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.get_json()["rows_imported"], 2000)
        self.assertLess(elapsed, 20)
        analytics = self.client.get("/api/analytics").get_json()
        self.assertEqual(analytics["summary"]["row_count"], 2000)


    def test_solar_check_verdicts_and_gate(self):
        self.login_user(self.client)
        # Clearly solar: verdict solar, confirm works without ack.
        preview = self.upload_csv(
            self.client,
            b"timestamp,irradiance_w_m2,power_w,energy_kwh\n"
            b"2026-01-01 10:00:00,800,500,1.2\n"
            b"2026-01-01 11:00:00,850,540,1.3\n", "solar.csv")
        self.assertEqual(preview["solar"]["verdict"], "solar")
        self.assertGreaterEqual(preview["solar"]["score"], 55)
        self.assertTrue(preview["solar"]["reasons"])
        self.assertFalse(preview["solar"]["requires_acknowledgement"])
        self.assertTrue(preview["importable"])
        response = self.confirm(self.client, preview["pending_id"])
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.get_json()["verified"])

        # Clearly non-solar: verdict not_solar, confirm blocked
        # server-side, nothing stored.
        preview = self.upload_csv(
            self.client,
            b"employee,department,salary,date\n"
            b"Asha,HR,50000,2026-01-01\n"
            b"Ravi,Sales,60000,2026-01-02\n", "employees.csv")
        self.assertEqual(preview["solar"]["verdict"], "not_solar")
        self.assertFalse(preview["importable"])
        response = self.confirm(self.client, preview["pending_id"],
                                solar_acknowledged=True)
        self.assertEqual(response.status_code, 422)
        self.assertIn("not look like solar", response.get_json()["error"])
        analytics = self.client.get("/api/analytics").get_json()
        self.assertEqual(analytics["summary"]["row_count"], 2)
        history = self.client.get("/api/history").get_json()
        self.assertEqual(len(history["imports"]), 1)

    def test_borderline_solar_requires_acknowledgement(self):
        self.login_user(self.client)
        preview = self.upload_csv(
            self.client,
            b"date,temperature_c,humidity_pct,voltage_v\n"
            b"2026-01-01,30,40,36.5\n"
            b"2026-01-02,31,42,36.8\n", "borderline.csv")
        self.assertEqual(preview["solar"]["verdict"], "possibly_solar")
        self.assertTrue(preview["solar"]["requires_acknowledgement"])
        # Without acknowledgement: blocked server-side.
        response = self.confirm(self.client, preview["pending_id"])
        self.assertEqual(response.status_code, 422)
        self.assertIn("possibly solar", response.get_json()["error"])
        self.assertEqual(
            self.client.get("/api/analytics").get_json()
            ["summary"]["row_count"], 0)
        # With explicit acknowledgement: imports.
        response = self.confirm(self.client, preview["pending_id"],
                                solar_acknowledged=True)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.get_json()["rows_imported"], 2)

    def test_clear_pending_preview(self):
        self.login_user(self.client)
        preview = self.upload_csv(
            self.client,
            b"timestamp,irradiance_w_m2,power_w\n"
            b"2026-01-01 10:00:00,800,500\n", "solar.csv")
        pending_id = preview["pending_id"]
        # CSRF required.
        response = self.client.delete(
            f"/api/imports/{pending_id}/preview")
        self.assertEqual(response.status_code, 400)
        # Another user cannot clear it (404, preview survives).
        other = self.app.test_client()
        self.login_user(other, email="other@example.com")
        response = other.delete(
            f"/api/imports/{pending_id}/preview",
            headers={"X-CSRF-Token": self.csrf_cookie(other)})
        self.assertEqual(response.status_code, 404)
        # Owner clears it.
        response = self.client.delete(
            f"/api/imports/{pending_id}/preview",
            headers={"X-CSRF-Token": self.csrf_cookie(self.client)})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.get_json()["cleared"])
        # Afterwards confirm and preview-download are gone; no data stored.
        self.assertEqual(
            self.confirm(self.client, pending_id).status_code, 404)
        self.assertEqual(self.client.get(
            f"/api/imports/{pending_id}/download?format=csv"
        ).status_code, 404)
        self.assertEqual(
            self.client.get("/api/analytics").get_json()
            ["summary"]["row_count"], 0)
        self.assertEqual(
            self.client.get("/api/history").get_json()["imports"], [])
        # Clearing twice is a clean 404.
        response = self.client.delete(
            f"/api/imports/{pending_id}/preview",
            headers={"X-CSRF-Token": self.csrf_cookie(self.client)})
        self.assertEqual(response.status_code, 404)

    def test_extracted_text_is_cleaned(self):
        from webapp.exporter import clean_extracted_text
        cleaned, truncated = clean_extracted_text(
            "Irradiance<br/>(W/m\u00b2) &amp; Temp&lt;br/&gt;done")
        self.assertNotIn("<br", cleaned)
        self.assertIn("&", cleaned)
        long_clean, truncated = clean_extracted_text("x" * 5000)
        self.assertTrue(truncated)
        self.assertLess(len(long_clean), 1600)

    # -- regression: solar PDF dataset must verify as solar ----------
    def _solar_pdf_bytes(self, literal_br=False):
        import fitz  # PyMuPDF is a production dependency
        headers = ["Date", "Plant ID", "Location",
                   "Irradiance\n(W/m²)", "Temp\n(°C)", "Humidity\n(%)",
                   "Wind\n(km/h)", "Generated\n(kWh)",
                   "Consumed\n(kWh)", "Efficiency\n(%)", "Status",
                   "Loss\n(kWh)", "Revenue\n(Rs)"]
        if literal_br:
            headers = [h.replace("\n", "<br/>") for h in headers]
        locations = ["Bhopal", "Chennai", "Lucknow", "Jaipur", "Delhi",
                     "Pune", "Indore", "Surat", "Nagpur", "Patna"]
        doc = fitz.open()
        page = doc.new_page(width=1190, height=842)
        y = 40
        page.insert_text((40, y), "SolarPlus Analytics - 50-Row Dataset",
                         fontsize=16)
        y += 24
        page.insert_text(
            (40, y),
            "Realistic simulated solar energy data | 5 days x 10 plants",
            fontsize=10)
        y += 18
        page.insert_text(
            (40, y),
            "Columns: Date, Plant_ID, Location, Solar_Irradiance, "
            "Temperature, Humidity, Wind_Speed, Energy_Generated, "
            "Panel_Efficiency, Energy_Loss, Revenue.", fontsize=9)
        y += 26
        widths = [70, 60, 80, 95, 70, 80, 80, 95, 95, 85, 60, 80, 90]

        def draw(cells, top, height):
            x = 40
            for cell, width in zip(cells, widths):
                page.draw_rect(fitz.Rect(x, top, x + width, top + height))
                for i, line in enumerate(str(cell).split("\n")):
                    page.insert_text((x + 3, top + 11 + i * 10), line,
                                     fontsize=8)
                x += width
            return top + height

        y = draw(headers, y, 26)
        for day in range(1, 6):
            for plant in range(1, 11):
                row = [f"2024-01-0{day}", f"SP{plant:03d}",
                       locations[plant - 1], "408.1", "15.1", "66.6",
                       "11.3", "7,428.72", "6,000.00", "18.2",
                       "Active", "200.00", "15,000.00"]
                y = draw(row, y, 13)
        return doc.tobytes()

    def test_solar_pdf_dataset_verifies_and_imports(self):
        self.login_user(self.client)
        for literal_br in (False, True):
            preview = self.upload_csv(
                self.client, self._solar_pdf_bytes(literal_br),
                "SolarPlus_Analytics_Dataset_50_Rows (2).pdf")
            self.assertEqual(preview["total_rows"], 50, preview)
            self.assertEqual(preview["solar"]["verdict"], "solar",
                             preview["solar"])
            self.assertGreaterEqual(preview["solar"]["score"], 80)
            self.assertTrue(preview["importable"])
            mapping = preview["suggested_mapping"]
            self.assertIn("irradiance_w_m2", mapping.values())
            self.assertIn("energy_kwh", mapping.values())
            self.assertIn("panel_efficiency_pct", mapping.values())
            self.assertNotIn("<br", " ".join(preview["columns"]))
            response = self.confirm(self.client, preview["pending_id"])
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.get_json()["rows_imported"], 50)
            self.assertTrue(response.get_json()["verified"])
        analytics = self.client.get("/api/analytics").get_json()
        self.assertEqual(analytics["summary"]["row_count"], 100)
        self.assertAlmostEqual(
            analytics["summary"]["fields"]["energy_kwh"]["mean"],
            7428.72, places=2)
        # Wind was km/h in the header, stored as m/s.
        self.assertAlmostEqual(
            analytics["summary"]["fields"]["wind_speed_ms"]["mean"],
            11.3 / 3.6, places=3)

    def test_header_normalisation_and_solar_scoring(self):
        from solarpulse.classification import solar_relevance
        from solarpulse.standardization import clean_header, suggest_mapping
        self.assertEqual(clean_header("Irradiance<br/>(W/m²)"),
                         "Irradiance (W/m²)")
        cols = ["Date", "Plant ID", "Location", "Irradiance<br/>(W/m²)",
                "Temp<br/>(°C)", "Humidity<br/>(%)", "Wind<br/>(km/h)",
                "Generated<br/>(kWh)", "Consumed<br/>(kWh)",
                "Efficiency<br/>(%)", "Status", "Loss<br/>(kWh)",
                "Revenue<br/>(₹)"]
        mapping = suggest_mapping(cols)
        self.assertEqual(mapping["Irradiance<br/>(W/m²)"],
                         "irradiance_w_m2")
        self.assertEqual(mapping["Generated<br/>(kWh)"], "energy_kwh")
        self.assertNotIn("Consumed<br/>(kWh)", mapping)
        row = dict(zip(cols, ["2024-01-05", "SP008", "Bhopal", "408.1",
                              "15.1", "66.6", "11.3", "7428.72", "6000",
                              "18.2", "Active", "200", "15000"]))
        # Even with almost no text evidence, the columns alone verify.
        result = solar_relevance("pdf", [row] * 50, "irradiance")
        self.assertEqual(result["verdict"], "solar")
        self.assertGreaterEqual(result["score"], 80)
        # Non-solar and unrelated content stay blocked.
        employee = [{"employee": "Asha", "department": "HR",
                     "salary": "50000", "date": "2026-01-01"}]
        self.assertEqual(
            solar_relevance("csv", employee, "")["verdict"], "not_solar")
        self.assertEqual(
            solar_relevance("txt", [], "A note about cooking rice.")
            ["verdict"], "not_solar")

    def test_ai_assistant_data_and_domain_answers(self):
        self.login_user(self.client)
        token = self.csrf_cookie(self.client)

        def ask(question):
            r = self.client.post(
                "/api/help", json={"question": question},
                headers={"X-CSRF-Token": token})
            self.assertEqual(r.status_code, 200, r.data)
            return r.get_json()

        # No data yet: honest, no invented numbers.
        data = ask("How much energy have I generated?")
        self.assertIn("no verified data", data["answer"])
        self.assertEqual(data["source"], "built-in")
        self.assertTrue(data["suggestions"])
        # Domain + site help work without any data/key.
        self.assertIn("W/m²", ask("What is irradiance?")["answer"])
        self.assertIn("kWh", ask("kW vs kWh?")["answer"])
        self.assertIn("Delete", ask("How do I delete an import?")
                      ["answer"])
        self.assertIn("CSV", ask("How do I download my data?")
                      ["answer"])

        preview = self.upload_csv(
            self.client, self._solar_pdf_bytes(),
            "SolarPlus_Analytics_Dataset_50_Rows.pdf")
        self.assertEqual(
            self.confirm(self.client, preview["pending_id"]).status_code,
            200)
        total = ask("How much energy have I generated?")
        self.assertIn("371,436", total["answer"])  # 50 x 7,428.72
        best = ask("Which plant is best?")
        self.assertIn("SP001", best["answer"])
        self.assertIn("Bhopal", ask("Which location is best?")["answer"])
        self.assertIn("outlier", ask("Any anomalies in my data?")
                      ["answer"])
        self.assertIn("50 verified", ask("Summarize my data")["answer"])
        # Auth required.
        anon = self.app.test_client()
        # Blocked before answering (CSRF/auth): never a 200 answer.
        self.assertIn(anon.post(
            "/api/help", json={"question": "hi"}).status_code,
            (400, 401))

    def test_all_buttons_and_controls_wired(self):
        # Public pages and CTAs.
        for path in ("/", "/faq", "/login", "/register",
                     "/forgot-password"):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        home = self.client.get("/").get_data(as_text=True)
        for href in ("/register", "/login", "/faq"):
            self.assertIn(f'href="{href}"', home)
        self.assertNotIn('href="#"', home)

        self.login_user(self.client)
        dashboard = self._all_pages_html(self.client)
        self.assertNotIn('href="#"', dashboard)
        self.assertNotIn('href="/dashboard#', dashboard)
        # Duplicate-id checks run per page in the multi-page test
        # (shared header ids repeat across pages by design).
        for element_id in (
                "file-input", "drop-zone", "analyse-button",
                "remove-file-button", "clear-preview-button",
                "confirm-checkbox", "solar-ack-checkbox",
                "confirm-button", "verified-badge", "preview-downloads",
                "analytics-body", "all-downloads", "insights",
                "insights-refresh-button", "help-question",
                "help-button", "help-clear-button", "help-suggestions",
                "help-chat", "history-body", "delete-all-button",
                "main-nav"):
            self.assertIn(f'id="{element_id}"', dashboard, element_id)
        # Confirm starts disabled until verified.
        self.assertRegex(dashboard,
                         r'id="confirm-button"[^>]*disabled')
        # Nav targets exist.
        for href in ("/", "/dashboard", "/import", "/analytics",
                     "/assistant", "/history", "/faq", "/profile"):
            self.assertIn(f'href="{href}"', dashboard, href)
        # JS handlers reference the same ids.
        js = self.client.get("/static/app.js").get_data(as_text=True)
        for element_id in ("analyse-button", "remove-file-button",
                           "clear-preview-button", "confirm-button",
                           "delete-all-button", "help-button",
                           "help-clear-button",
                           "insights-refresh-button", "analytics-body",
                           "history-body"):
            self.assertIn(element_id, js, element_id)
        nav_js = self.client.get("/static/nav.js").get_data(as_text=True)
        self.assertIn("nav-toggle", nav_js)
        # Profile controls.
        profile = self.client.get("/profile").get_data(as_text=True)
        self.assertIn("Save name", profile)
        self.assertIn("Change password", profile)
        # Logout works.
        token = self.csrf_cookie(self.client)
        r = self.client.post("/logout", data={"csrf_token": token})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get("/api/me").status_code, 401)



    def test_dark_mode_toggle_and_premium_landing(self):
        # Theme toggle + early theme script on public and auth pages.
        for path in ("/", "/faq", "/login", "/register"):
            html = self.client.get(path).get_data(as_text=True)
            self.assertIn('id="theme-toggle"', html, path)
            self.assertIn("/static/theme.js", html, path)
            ids = re.findall(r'id="([^"]+)"', html)
            self.assertEqual(len(ids), len(set(ids)), path)
        home = self.client.get("/").get_data(as_text=True)
        for feature in ("Solar verification first", "AI Assistant",
                        "Download in any format", "Universal import",
                        "format-chips", "How it works"):
            self.assertIn(feature, home)
        self.assertNotIn('href="#"', home)
        # Dark palette + toggle logic shipped.
        css = self.client.get("/static/styles.css").get_data(as_text=True)
        self.assertIn('[data-theme="dark"]', css)
        self.assertIn("prefers-reduced-motion", css)
        theme_js = self.client.get("/static/theme.js").get_data(as_text=True)
        self.assertIn("solarpulse-theme", theme_js)
        self.assertIn("prefers-color-scheme", theme_js)
        self.assertIn("theme-toggle", theme_js)
        # FAQ is an accordion now.
        faq = self.client.get("/faq").get_data(as_text=True)
        self.assertGreaterEqual(faq.count("<details"), 8)
        self.assertIn("<summary>", faq)


    # -- charts / ML / alerts / reports --------------------------------
    def _ml_csv(self, rows=60):
        lines = ["timestamp,Plant ID,Location,irradiance_w_m2,"
                 "temperature_c,humidity_pct,wind_speed_ms,power_w,"
                 "energy_kwh,panel_efficiency_pct"]
        for i in range(rows):
            irr = 200 + (i % 10) * 70
            temp = 25 + (i % 5)
            hum = 60 - (i % 7)
            wind = 2 + (i % 4) * 0.5
            energy = round(0.02 * irr - 0.05 * temp + 2, 4)
            day = 1 + i // 10
            lines.append(
                f"2026-12-{day:02d} {6 + i % 10:02d}:00,SP{i % 5:03d},"
                f"Bhopal,{irr},{temp},{hum},{wind},{energy * 100},"
                f"{energy},19.0")
        return ("\n".join(lines) + "\n").encode()

    def _import_bytes(self, client, payload, filename="data.csv"):
        preview = self.upload_csv(client, payload, filename)
        response = self.confirm(client, preview["pending_id"])
        self.assertEqual(response.status_code, 200, response.data)
        return response.get_json()["import_id"]

    def test_charts_aggregation_and_empty_state(self):
        self.login_user(self.client)
        data = self.client.get("/api/charts").get_json()
        self.assertEqual(data["row_count"], 0)
        self.assertFalse(data["energy_over_time"]["available"])
        self.assertIn("message", data["energy_over_time"])
        self.assertEqual(
            self.app.test_client().get("/api/charts").status_code, 401)
        self._import_bytes(self.client, self._ml_csv())
        data = self.client.get("/api/charts").get_json()
        self.assertEqual(data["row_count"], 60)
        energy = data["energy_over_time"]
        self.assertTrue(energy["available"])
        self.assertEqual(len(energy["points"]), 6)
        self.assertEqual(energy["unit"], "kWh")
        self.assertGreater(energy["total"], 0)
        groups = data["group_comparison"]
        self.assertTrue(groups["available"])
        self.assertEqual(groups["kind"], "plant")
        self.assertEqual(len(groups["bars"]), 5)
        scatter = data["scatter"]
        self.assertTrue(scatter["available"])
        self.assertEqual(scatter["points_total"], 60)
        self.assertGreater(scatter["trend"]["correlation"], 0.9)
        eff = data["efficiency"]
        self.assertTrue(eff["available"])
        self.assertEqual(eff["mode"], "time")

    def test_ml_prediction_model_and_endpoint(self):
        self.login_user(self.client)
        token = self.csrf_cookie(self.client)
        model = self.client.get("/api/predict/model").get_json()
        self.assertFalse(model["ok"])
        self.assertIn("20", model["message"])
        r = self.client.post(
            "/api/predict", json={"irradiance_w_m2": 800},
            headers={"X-CSRF-Token": token})
        self.assertEqual(r.status_code, 422)
        self._import_bytes(self.client, self._ml_csv())
        model = self.client.get("/api/predict/model").get_json()
        self.assertTrue(model["ok"], model)
        self.assertEqual(model["target"], "energy_kwh")
        self.assertEqual(model["rows_used"], 60)
        self.assertGreater(model["test"]["r2"], 0.9)
        self.assertLess(model["test"]["mae"], 0.5)
        self.assertIn("irradiance_w_m2", model["feature_fields"])
        self.assertIsNotNone(model["scenario"])
        self.assertIn("not a weather forecast",
                      model["scenario"]["label"])
        # Known relationship: 0.02*800 - 0.05*30 + 2 = 16.5 kWh.
        r = self.client.post(
            "/api/predict",
            json={"irradiance_w_m2": 800, "temperature_c": 30,
                  "humidity_pct": 50, "wind_speed_ms": 3},
            headers={"X-CSRF-Token": token})
        self.assertEqual(r.status_code, 200, r.data)
        result = r.get_json()
        self.assertAlmostEqual(result["prediction"], 16.5, delta=1.0)
        self.assertEqual(result["unit"], "kWh")
        r = self.client.post(
            "/api/predict",
            json={"irradiance_w_m2": 99999, "temperature_c": 30,
                  "humidity_pct": 50, "wind_speed_ms": 3},
            headers={"X-CSRF-Token": token})
        self.assertEqual(r.status_code, 400)
        r = self.client.post(
            "/api/predict", json={"temperature_c": 30},
            headers={"X-CSRF-Token": token})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(
            self.app.test_client().get(
                "/api/predict/model").status_code, 401)
        self.assertIn(self.client.post(
            "/api/predict", json={"irradiance_w_m2": 1}).status_code,
            (400, 401))

    def test_alerts_generation_dismiss_and_ownership(self):
        self.login_user(self.client)
        token = self.csrf_cookie(self.client)
        self.assertEqual(
            self.app.test_client().get("/api/alerts").status_code, 401)
        empty = self.client.get("/api/alerts").get_json()
        self.assertEqual(empty["counts"]["active"], 0)
        lines = ["timestamp,Plant ID,Location,irradiance_w_m2,"
                 "temperature_c,humidity_pct,wind_speed_ms,power_w,"
                 "energy_kwh,panel_efficiency_pct"]
        for day in (1, 2, 6):
            for hour in (9, 10, 11, 12):
                lines.append(
                    f"2026-12-{day:02d} {hour}:00,SP_GOOD,Bhopal,800,"
                    f"30,50,3,1000,10.0,19.0")
                lines.append(
                    f"2026-12-{day:02d} {hour}:00,SP_BAD,Bhopal,800,"
                    f"30,50,3,400,4.0,8.0")
        lines.append("2026-12-06 12:00,SP_GOOD,Bhopal,800,30,50,3,"
                     "1000,10.0,19.0")  # duplicate
        self._import_bytes(
            self.client, ("\n".join(lines) + "\n").encode())
        data = self.client.get("/api/alerts").get_json()
        keys = {a["key"] for a in data["alerts"]}
        self.assertIn("underperforming-plant-sp-bad", keys)
        self.assertIn("low-efficiency", keys)
        self.assertIn("missing-data-gaps", keys)
        self.assertIn("duplicate-readings", keys)
        self.assertEqual(data["counts"]["active"], len(data["alerts"]))
        bad = next(a for a in data["alerts"]
                   if a["key"] == "underperforming-plant-sp-bad")
        self.assertIn("SP_BAD", bad["detail"])
        other = self.app.test_client()
        self.login_user(other, email="other@example.com")
        r = other.post(
            "/api/alerts/dismiss",
            json={"key": "underperforming-plant-sp-bad"},
            headers={"X-CSRF-Token": self.csrf_cookie(other)})
        self.assertEqual(r.status_code, 404)
        r = self.client.post(
            "/api/alerts/dismiss",
            json={"key": "underperforming-plant-sp-bad"},
            headers={"X-CSRF-Token": token})
        self.assertEqual(r.status_code, 200, r.data)
        after = self.client.get("/api/alerts").get_json()
        self.assertNotIn("underperforming-plant-sp-bad",
                         {a["key"] for a in after["alerts"]})
        self.assertEqual(after["counts"]["dismissed"], 1)
        with_dismissed = self.client.get(
            "/api/alerts?include_dismissed=1").get_json()
        dismissed = [a for a in with_dismissed["alerts"]
                     if a["dismissed"]]
        self.assertEqual(len(dismissed), 1)
        r = self.client.post("/api/alerts/restore-all",
                             headers={"X-CSRF-Token": token})
        self.assertEqual(r.get_json()["restored"], 1)
        self.assertIn("underperforming-plant-sp-bad",
                      {a["key"] for a in
                       self.client.get("/api/alerts").get_json()
                       ["alerts"]})

    def test_reports_pdf_xlsx_csv_and_auth(self):
        self.login_user(self.client)
        self.assertEqual(
            self.client.get("/api/report?format=pdf").status_code, 400)
        self.assertEqual(
            self.app.test_client().get(
                "/api/report?format=pdf").status_code, 401)
        self._import_bytes(self.client, self._ml_csv())
        pdf = self.client.get("/api/report?format=pdf")
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.data.startswith(b"%PDF"))
        self.assertIn("solarpulse-report.pdf",
                      pdf.headers["Content-Disposition"])
        xlsx = self.client.get("/api/report?format=xlsx")
        self.assertEqual(xlsx.status_code, 200)
        self.assertTrue(xlsx.data.startswith(b"PK"))
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(xlsx.data))
        self.assertEqual(wb.sheetnames,
                         ["Summary", "Daily", "Plants", "Alerts",
                          "Readings"])
        summary_text = " ".join(
            str(c.value) for row in wb["Summary"].iter_rows()
            for c in row if c.value)
        self.assertIn("Total recorded energy", summary_text)
        self.assertGreater(wb["Readings"].max_row, 60)
        csv_report = self.client.get("/api/report?format=csv")
        self.assertEqual(csv_report.status_code, 200)
        text = csv_report.get_data(as_text=True)
        self.assertIn("SolarPulse Analytics report", text)
        self.assertIn("Key figures", text)
        self.assertIn("Alerts", text)
        self.assertEqual(
            self.client.get("/api/report?format=docx").status_code,
            400)

    def test_ai_answers_prediction_and_alerts(self):
        self.login_user(self.client)
        token = self.csrf_cookie(self.client)

        def ask(question):
            r = self.client.post(
                "/api/help", json={"question": question},
                headers={"X-CSRF-Token": token})
            self.assertEqual(r.status_code, 200, r.data)
            return r.get_json()["answer"]

        self.assertIn("can't predict yet",
                      ask("Predict my energy generation"))
        self.assertIn("No alerts yet",
                      ask("Any alerts for my data?"))
        self._import_bytes(self.client, self._ml_csv())
        answer = ask("Predict my energy generation")
        self.assertIn("R²", answer)
        self.assertIn("verified rows", answer)
        self.assertIn("report", ask("How do I download a report?")
                      .lower())

    def test_dashboard_charts_alerts_prediction_controls(self):
        self.login_user(self.client)
        dashboard = self._all_pages_html(self.client)
        for element_id in (
                "chart", "chart-groups", "chart-scatter",
                "chart-efficiency", "chart-energy-table",
                "report-downloads", "alerts", "alerts-body",
                "alerts-badge", "alerts-count",
                "alerts-refresh-button", "alerts-restore-button",
                "prediction", "prediction-model", "prediction-form",
                "prediction-scenario", "predict-button",
                "prediction-result", "predict-irradiance_w_m2",
                "predict-temperature_c", "predict-humidity_pct",
                "predict-wind_speed_ms"):
            self.assertIn(f'id="{element_id}"', dashboard, element_id)
        for href in ("/alerts", "/prediction"):
            self.assertIn(f'href="{href}"', dashboard, href)
        js = self.client.get("/static/app.js").get_data(as_text=True)
        for token in ("loadCharts", "loadAlerts", "loadPrediction",
                      "submitPrediction", "dismissAlert",
                      "restoreAlerts", "reportButtons",
                      "/api/charts", "/api/alerts", "/api/predict",
                      "/api/report"):
            self.assertIn(token, js, token)
        css = self.client.get("/static/styles.css").get_data(as_text=True)
        for token in (".chart-line", ".alert-critical",
                      ".alerts-badge", "var(--accent)"):
            self.assertIn(token, css, token)
        faq = self.client.get("/faq").get_data(as_text=True)
        self.assertIn("ML Prediction", faq)
        self.assertIn("Alerts and reports", faq)


    # -- innovative features -------------------------------------------
    def _innovate_csv(self):
        lines = ["timestamp,Plant ID,Location,irradiance_w_m2,"
                 "temperature_c,humidity_pct,wind_speed_ms,power_w,"
                 "energy_kwh,panel_efficiency_pct"]
        plants = [("SP001", "Bhopal", 20.0, 1.0),
                  ("SP002", "Chennai", 18.0, 0.9),
                  ("SP003", "Lucknow", 12.0, 0.55),
                  ("SP004", "Atlantis", 17.0, 0.85)]
        for day in range(1, 11):
            irr = 500 + day * 20
            for plant, city, eff, factor in plants:
                energy = round(irr * 0.02 * factor, 4)
                lines.append(
                    f"2026-01-{day:02d} 12:00,{plant},{city},{irr},"
                    f"30,50,3,{energy * 100},{energy},{eff}")
        return ("\n".join(lines) + "\n").encode()

    def test_simulator_impact_and_settings(self):
        self.login_user(self.client)
        token = self.csrf_cookie(self.client)
        # No data: honest refusal, manual baseline works.
        r = self.client.post("/api/simulate", json={},
                             headers={"X-CSRF-Token": token})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(r.get_json()["ok"])
        r = self.client.post(
            "/api/simulate",
            json={"manual_baseline_kwh": 100,
                  "additional_panels_pct": 100},
            headers={"X-CSRF-Token": token})
        data = r.get_json()
        self.assertTrue(data["ok"])
        self.assertAlmostEqual(data["scenario"]["daily_kwh"], 200.0)
        self.assertAlmostEqual(data["scenario"]["delta_pct"], 100.0)
        # +100% panels but 50% soiling cancels out.
        r = self.client.post(
            "/api/simulate",
            json={"manual_baseline_kwh": 100,
                  "additional_panels_pct": 100, "soiling_pct": 50},
            headers={"X-CSRF-Token": token})
        self.assertAlmostEqual(
            r.get_json()["scenario"]["daily_kwh"], 100.0)
        # Cleaning removes the soiling loss.
        r = self.client.post(
            "/api/simulate",
            json={"manual_baseline_kwh": 100, "soiling_pct": 50,
                  "cleaning": True},
            headers={"X-CSRF-Token": token})
        self.assertAlmostEqual(
            r.get_json()["scenario"]["daily_kwh"], 100.0)
        r = self.client.post(
            "/api/simulate", json={"cloud_cover_pct": 500},
            headers={"X-CSRF-Token": token})
        self.assertEqual(r.status_code, 400)
        self.assertIn(self.app.test_client().post(
            "/api/simulate", json={}).status_code, (400, 401))
        # Impact empty -> honest; after import, math checks out.
        self.assertFalse(self.client.get("/api/impact").get_json()["ok"])
        self._import_bytes(self.client, self._innovate_csv())
        impact = self.client.get("/api/impact").get_json()
        self.assertTrue(impact["ok"], impact)
        total = impact["total_energy_kwh"]
        self.assertGreater(total, 0)
        self.assertAlmostEqual(impact["co2_avoided_kg"],
                               round(total * 0.82, 2), places=2)
        self.assertAlmostEqual(impact["money_saved_inr"],
                               round(total * 8.0, 2), places=2)
        self.assertTrue(impact["assumptions"])
        # Simulator now uses verified baseline.
        r = self.client.post("/api/simulate", json={},
                             headers={"X-CSRF-Token": token})
        data = r.get_json()
        self.assertTrue(data["ok"])
        self.assertIn("verified average", data["baseline_source"])
        self.assertAlmostEqual(data["scenario"]["delta_pct"], 0.0)
        # Settings persist per user and drive impact.
        r = self.client.post(
            "/api/settings",
            json={"tariff_inr_per_kwh": 10, "co2_kg_per_kwh": 0.5},
            headers={"X-CSRF-Token": token})
        self.assertEqual(r.status_code, 200, r.data)
        settings = self.client.get("/api/settings").get_json()["settings"]
        self.assertEqual(settings["tariff_inr_per_kwh"], 10)
        impact = self.client.get("/api/impact").get_json()
        self.assertAlmostEqual(impact["money_saved_inr"],
                               round(total * 10, 2), places=2)
        r = self.client.post(
            "/api/settings",
            json={"tariff_inr_per_kwh": 999, "co2_kg_per_kwh": 0.5},
            headers={"X-CSRF-Token": token})
        self.assertEqual(r.status_code, 400)
        other = self.app.test_client()
        self.login_user(other, email="other@example.com")
        other_settings = other.get("/api/settings").get_json()["settings"]
        self.assertEqual(other_settings["tariff_inr_per_kwh"], 8.0)

    def test_health_map_leaderboard_recommendations(self):
        self.login_user(self.client)
        self.assertFalse(
            self.client.get("/api/health-scores").get_json()["ok"])
        self._import_bytes(self.client, self._innovate_csv())
        health = self.client.get("/api/health-scores").get_json()
        self.assertTrue(health["ok"], health)
        self.assertEqual(len(health["groups"]), 4)
        scores = [g["score"] for g in health["groups"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        worst = health["groups"][-1]
        self.assertEqual(worst["name"], "SP003")
        self.assertTrue(worst["reasons"] and worst["actions"])
        self.assertIn(worst["grade"], "ABCDE")
        self.assertIn("Heuristic", health["method"])

        map_data = self.client.get("/api/map").get_json()
        cities = {m["location"] for m in map_data["markers"]}
        self.assertEqual(cities, {"Bhopal", "Chennai", "Lucknow"})
        bhopal = [m for m in map_data["markers"]
                  if m["location"] == "Bhopal"][0]
        self.assertAlmostEqual(bhopal["lat"], 23.26, places=1)
        self.assertEqual(bhopal["performance"], "good")
        unknown = map_data["unknown_locations"]
        self.assertEqual(len(unknown), 1)
        self.assertEqual(unknown[0]["location"], "Atlantis")

        board = self.client.get("/api/leaderboard").get_json()
        self.assertTrue(board["ok"])
        self.assertEqual(board["entries"][0]["name"], "SP001")
        self.assertEqual(board["entries"][0]["medal"], "🥇")
        self.assertEqual(board["weekly_champion"]["name"], "SP001")
        all_badges = " ".join(
            b for e in board["entries"] for b in e["badges"])
        self.assertIn("Peak Performer", all_badges)
        self.assertIn("Most Efficient", all_badges)

        recs = self.client.get("/api/recommendations").get_json()
        self.assertTrue(recs["ok"], recs)
        self.assertGreaterEqual(len(recs["recommendations"]), 2)
        priorities = [r["priority"] for r in recs["recommendations"]]
        self.assertEqual(priorities,
                         list(range(1, len(priorities) + 1)))
        for rec in recs["recommendations"]:
            self.assertTrue(rec["method"])
            self.assertIn(rec["confidence"], ("High", "Medium", "Low"))
        titles = " ".join(r["title"] for r in recs["recommendations"])
        self.assertIn("SP003", titles)
        for path in ("/api/health-scores", "/api/map",
                     "/api/leaderboard", "/api/recommendations",
                     "/api/impact", "/api/forecast",
                     "/api/photo-analysis", "/api/settings"):
            self.assertEqual(
                self.app.test_client().get(path).status_code, 401, path)

    def test_weather_forecast_mocked(self):
        from datetime import date, timedelta
        from unittest import mock
        from webapp import forecast as forecastmod
        self.login_user(self.client)
        self._import_bytes(self.client, self._innovate_csv())
        today = date.today()
        times, radiation = [], []
        for offset in (0, 1):
            day = (today + timedelta(days=offset)).isoformat()
            for hour in range(24):
                times.append(f"{day}T{hour:02d}:00")
                radiation.append(600.0 if 8 <= hour <= 16 else 0.0)
        payload = {"hourly": {
            "time": times,
            "shortwave_radiation": radiation,
            "temperature_2m": [30.0] * 48,
            "relative_humidity_2m": [50.0] * 48,
            "wind_speed_10m": [10.8] * 48,  # km/h -> 3 m/s
            "cloud_cover": [20.0] * 48,
        }}
        forecastmod._cache.clear()
        with mock.patch.object(forecastmod, "_http_get_json",
                               return_value=payload) as fetch:
            data = self.client.get("/api/forecast").get_json()
        self.assertTrue(fetch.called)
        self.assertTrue(data["ok"], data)
        locations = {loc["location"] for loc in data["locations"]}
        self.assertTrue({"Bhopal", "Chennai", "Lucknow"} <= locations)
        first = data["locations"][0]
        self.assertEqual(first["weather"]["irradiance_w_m2"], 600.0)
        self.assertEqual(first["weather"]["wind_speed_ms"], 3.0)
        self.assertIn("Open-Meteo", first["weather"]["source"])
        self.assertIsNotNone(first["prediction"])
        self.assertLessEqual(first["prediction"]["low"],
                             first["prediction"]["value"])
        self.assertGreaterEqual(first["prediction"]["high"],
                                first["prediction"]["value"])
        # Explicit city + unknown city.
        forecastmod._cache.clear()
        with mock.patch.object(forecastmod, "_http_get_json",
                               return_value=payload):
            data = self.client.get(
                "/api/forecast?city=Delhi").get_json()
        self.assertEqual(data["locations"][0]["location"], "Delhi")
        data = self.client.get("/api/forecast?city=Atlantis").get_json()
        self.assertFalse(data["ok"])
        self.assertIn("not in the built-in city list", data["message"])
        # Network failure: honest fallback, nothing invented.
        forecastmod._cache.clear()
        with mock.patch.object(forecastmod, "_http_get_json",
                               side_effect=OSError("down")):
            data = self.client.get(
                "/api/forecast?city=Delhi").get_json()
        self.assertFalse(data["ok"])
        self.assertIn("unreachable",
                      data["locations"][0]["message"])

    def test_panel_photo_analysis(self):
        from PIL import Image, ImageDraw
        self.login_user(self.client)
        token = self.csrf_cookie(self.client)
        img = Image.new("RGB", (320, 240), (25, 60, 160))
        draw = ImageDraw.Draw(img)
        for x in range(0, 320, 40):
            draw.line([x, 0, x, 240], fill=(180, 210, 255), width=3)
        for y in range(0, 240, 40):
            draw.line([0, y, 320, y], fill=(180, 210, 255), width=3)
        draw.rectangle([0, 180, 320, 240], fill=(150, 105, 60))
        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        response = self.client.post(
            "/api/photo-analysis",
            data={"photo": (io.BytesIO(buffer.getvalue()), "panel.png"),
                  "plant": "SP001"},
            headers={"X-CSRF-Token": token},
            content_type="multipart/form-data")
        self.assertEqual(response.status_code, 200, response.data)
        result = response.get_json()
        self.assertTrue(result["ok"])
        self.assertEqual(result["plant"], "SP001")
        self.assertGreater(result["metrics"]["dust_like_pct"], 5)
        self.assertGreater(result["metrics"]["blue_panel_pct"], 20)
        self.assertIn("not electrical data", result["disclaimer"])
        self.assertIn("not stored", result["disclaimer"])
        history = self.client.get("/api/photo-analysis").get_json()
        self.assertEqual(len(history["history"]), 1)
        self.assertEqual(history["history"][0]["plant"], "SP001")
        # Other user sees none of it.
        other = self.app.test_client()
        self.login_user(other, email="other@example.com")
        self.assertEqual(
            other.get("/api/photo-analysis").get_json()["history"], [])
        # Invalid file rejected; auth enforced.
        response = self.client.post(
            "/api/photo-analysis",
            data={"photo": (io.BytesIO(b"not an image"), "x.png")},
            headers={"X-CSRF-Token": token},
            content_type="multipart/form-data")
        self.assertEqual(response.status_code, 400)
        self.assertIn(self.app.test_client().post(
            "/api/photo-analysis", data={}).status_code, (400, 401))

    def test_pwa_voice_and_innovate_controls(self):
        self.login_user(self.client)
        manifest = self.client.get("/static/manifest.webmanifest")
        self.assertEqual(manifest.status_code, 200)
        manifest_data = json.loads(manifest.get_data(as_text=True))
        self.assertEqual(manifest_data["name"], "SolarPulse Analytics")
        self.assertEqual(manifest_data["display"], "standalone")
        self.assertTrue(manifest_data["icons"])
        sw = self.client.get("/sw.js")
        self.assertEqual(sw.status_code, 200)
        self.assertEqual(sw.headers.get("Service-Worker-Allowed"), "/")
        sw_text = sw.get_data(as_text=True)
        self.assertIn("/api/", sw_text)
        self.assertIn("never cached", sw_text)
        self.assertEqual(self.client.get("/offline").status_code, 200)
        icon = self.client.get("/icons/icon-192.png")
        self.assertEqual(icon.status_code, 200)
        self.assertEqual(icon.content_type, "image/png")
        self.assertTrue(icon.data.startswith(b"\x89PNG"))
        self.assertEqual(
            self.client.get("/icons/icon-999.png").status_code, 404)

        dashboard = self._all_pages_html(self.client)
        for element_id in (
                "twin", "sim-additional_panels_pct", "sim-cleaning",
                "twin-result", "impact", "impact-body",
                "impact-tariff", "impact-card-button", "health",
                "health-body", "plant-map", "map-body", "leaderboard",
                "leaderboard-body", "recommendations",
                "recommendations-body", "forecast", "forecast-form",
                "forecast-body", "photo", "photo-form", "photo-input",
                "photo-history", "voice-button", "speak-toggle",
                "innovate-toggle", "innovate-menu",
                "install-app-button"):
            self.assertIn(f'id="{element_id}"', dashboard, element_id)
        self.assertIn('rel="manifest"', dashboard)
        for href in ("/twin", "/impact", "/panel-health", "/map",
                     "/leaderboard", "/recommendations",
                     "/forecast", "/photo"):
            self.assertIn(f'href="{href}"', dashboard, href)
        js = self.client.get("/static/innovate.js").get_data(as_text=True)
        for token in ("/api/simulate", "/api/impact", "/api/settings",
                      "/api/health-scores", "/api/map",
                      "/api/leaderboard", "/api/recommendations",
                      "/api/forecast", "/api/photo-analysis",
                      "SpeechRecognition", "speechSynthesis",
                      "INDIA_OUTLINE", "downloadAchievementCard",
                      "refreshInnovate"):
            self.assertIn(token, js, token)
        pwa_js = self.client.get("/static/pwa.js").get_data(as_text=True)
        self.assertIn("serviceWorker", pwa_js)
        self.assertIn("beforeinstallprompt", pwa_js)
        css = self.client.get("/static/styles.css").get_data(as_text=True)
        for token in (".nav-menu", ".anchor-chips", ".health-card",
                      ".plant-map", ".marker-good", ".rec-card"):
            self.assertIn(token, css, token)
        faq = self.client.get("/faq").get_data(as_text=True)
        for token in ("Solar Twin", "carbon and money",
                      "weather forecast", "install SolarPulse",
                      "Panel Photo Analysis"):
            self.assertIn(token, faq, token)

    def test_ai_answers_innovative_features(self):
        self.login_user(self.client)
        token = self.csrf_cookie(self.client)
        self._import_bytes(self.client, self._innovate_csv())

        def ask(question):
            r = self.client.post(
                "/api/help", json={"question": question},
                headers={"X-CSRF-Token": token})
            self.assertEqual(r.status_code, 200, r.data)
            return r.get_json()["answer"]

        self.assertIn("health scores",
                      ask("What is my panel health score?").lower())
        self.assertIn("CO₂", ask("How much CO2 have I avoided?"))
        self.assertIn("recommendations",
                      ask("What should I improve first?").lower())
        self.assertIn("Solar Twin",
                      ask("How does the what-if simulator work?"))
        self.assertIn("not electrical data",
                      ask("Analyse a panel photo for dust"))
        self.assertIn("Install button",
                      ask("How do I install the app on my phone?"))
        self.assertIn("Leaderboard", ask("Show the leaderboard"))
        self.assertIn("Open-Meteo",
                      ask("What is the weather forecast?"))


    def test_multi_page_website_pages_nav_and_dark_mode(self):
        # Anonymous: public pages 200, protected pages redirect to login.
        for path in ("/", "/faq", "/login", "/register",
                     "/forgot-password"):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        for path in self.FEATURE_PAGE_PATHS + ("/profile",):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 302, path)
            self.assertIn("/login", response.headers["Location"], path)
        # /health stays the JSON health-check, not a page.
        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.get_json()["status"], "ok")

        self.login_user(self.client)
        titles = {
            "/dashboard": "Dashboard", "/import": "Import Solar Data",
            "/analytics": "Analytics", "/alerts": "Alerts",
            "/prediction": "ML Prediction", "/forecast": "Weather Forecast",
            "/twin": "Solar Twin Simulator", "/impact": "Carbon",
            "/panel-health": "Panel Health", "/map": "Plant Map",
            "/leaderboard": "Leaderboard",
            "/recommendations": "Recommendations",
            "/photo": "Photo Analysis", "/assistant": "AI Assistant",
            "/history": "Import History",
        }
        for path, title in titles.items():
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            html = response.get_data(as_text=True)
            self.assertIn(f"<title>{title}", html, path)
            # Premium chrome on every page: dark toggle + theme script.
            self.assertIn('id="theme-toggle"', html, path)
            self.assertIn("/static/theme.js", html, path)
            # Main menu links to real pages, never dashboard anchors.
            self.assertNotIn('href="/dashboard#', html, path)
            self.assertNotIn('href="#"', html, path)
            # Active nav state for this page.
            self.assertIn("nav-active", html, path)
            # No duplicate ids within a page.
            ids = re.findall(r'id="([^"]+)"', html)
            self.assertEqual(len(ids), len(set(ids)),
                             (path, [i for i in ids
                                     if ids.count(i) > 1]))
        # Overview is a summary with quick links, not every feature.
        overview = self.client.get("/dashboard").get_data(as_text=True)
        for token in ("overview-kpis", "overview-alerts",
                      "overview-health", "overview-recent", "quick-card"):
            self.assertIn(token, overview, token)
        self.assertNotIn('id="file-input"', overview)
        self.assertNotIn('id="twin"', overview)
        # Feature controls live on their own pages only.
        self.assertIn('id="file-input"',
                      self.client.get("/import").get_data(as_text=True))
        self.assertIn('id="chart"',
                      self.client.get("/analytics").get_data(as_text=True))
        self.assertIn('id="voice-button"',
                      self.client.get("/assistant").get_data(as_text=True))
        # Old anchor links redirect client-side via nav.js mapping.
        nav_js = self.client.get("/static/nav.js").get_data(as_text=True)
        for token in ('"#import": "/import"', '"#health": "/panel-health"',
                      '"#ai-assistant": "/assistant"'):
            self.assertIn(token, nav_js, token)
        # Page-specific JS guards: loaders check element existence.
        app_js = self.client.get("/static/app.js").get_data(as_text=True)
        self.assertIn('if (!document.getElementById("analytics-empty"))',
                      app_js)
        innovate_js = self.client.get(
            "/static/innovate.js").get_data(as_text=True)
        self.assertIn('document.getElementById("twin")', innovate_js)
        self.assertNotIn('if (!document.getElementById("twin")) return;',
                         innovate_js.split("DOMContentLoaded")[-1])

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
