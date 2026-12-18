# ☀️ SolarPulse Analytics

### 🌐 Live website: [solarpulse-analytics.onrender.com](https://solarpulse-analytics.onrender.com)

[![Live Website](https://img.shields.io/badge/🌐_Live_Website-solarpulse--analytics.onrender.com-orange?style=for-the-badge)](https://solarpulse-analytics.onrender.com)

A clean, full-fledged web application for solar data: **real accounts**
(register, email OTP verification, login, forgot/reset password) and a
**Universal Multimodal Data Import System** — structured datasets,
technical documents, PDFs and images go through one pipeline, and only
**user-verified numerical measurements** ever reach storage, analytics
or machine learning.

There is no fake login, no demo account and no sample-data button.
Every user sees only their own imports, readings, analytics and history.

![Tests](https://img.shields.io/badge/tests-63%20passing-brightgreen)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)

---

## Features

### Accounts & security
- **Register** with name, email and password (validated).
- **Email OTP verification** — a real 6-digit code is sent via SMTP;
  accounts cannot log in until verified. Codes expire in 10 minutes,
  allow max 5 attempts, and can be re-sent at most once a minute.
- **Login / logout** with DB-backed sessions (only a hash of the
  session token is stored; `HttpOnly`, `SameSite=Lax` cookie).
- **Forgot / reset password** via emailed OTP; resetting invalidates
  all existing sessions.
- Passwords hashed with **PBKDF2-HMAC-SHA256** (600,000 iterations,
  per-user salt). OTP codes stored only as HMAC hashes, never returned
  by any API.
- **CSRF protection** (double-submit cookie), rate limiting on
  auth/OTP endpoints, generic auth errors, security headers.
- If SMTP is not configured, registration honestly returns
  **503 "email service not configured"** — it never fakes a send.

### Universal data import (authenticated Import page)
- **15 formats**: CSV, XLSX, XLS, JSON, XML, Parquet, TXT, TSV,
  Markdown, PDF, DOCX, JPG, JPEG, PNG, WEBP (+ API JSON/CSV via CLI).
- Content-based detection (magic bytes, not just extensions).
- Classification: *structured solar dataset*, *technical document*,
  *image-based document*, *solar panel photograph*, or
  *unsupported/unrelated* — with a plain-English reason.
- Extraction preview with **editable rows**, column mapping to the
  canonical solar schema, and a validation report.
- **Solar check first**: before import, every file gets an explicit
  solar-or-not analysis (verdict, 0–100 score, reasons and missing
  signals from recognised solar columns/units/terminology). Clearly
  non-solar files are blocked server-side; borderline files need the
  user to explicitly confirm "this is solar data". The chosen file
  can be removed/cleared at any stage (the pending preview is deleted
  server-side), and the flow is shown as 1 Choose file → 2 Solar
  check → 3 Preview & verify → 4 Import, with a "Verified by you"
  state before confirming.
- **Verification gate**: nothing is imported until the signed-in user
  reviews and explicitly confirms. Photographs and unverified OCR
  never enter analytics/ML. Missing values stay missing.
- Per-user **analytics** (summary stats, daily energy,
  irradiance↔power correlation, linear-regression power model) and
  **import history**, computed only from that user's verified data.
- **Fast large imports**: preview renders the first 100 rows for
  editing (confirming imports *all* rows from the server copy) and
  readings are bulk-inserted in chunks — 5,000 rows confirm in well
  under a second locally.
- **Delete data**: remove a single import (with its readings) or
  erase all imported data, with confirmation; ownership + CSRF
  enforced.
- **Download anywhere**: extracted preview, each import, or all
  verified data as CSV, TSV, JSON, XML, Markdown, TXT, XLSX or PDF.
- **Solar-or-not check first**: every upload is scored with reasons
  (recognised columns after header/unit normalisation — including
  PDF/DOCX tables with `<br/>` markup in headers — solar terminology,
  plant-dataset context columns and numeric density). Clearly solar
  proceeds, possibly-solar needs explicit user acknowledgement, and
  non-solar files are blocked server-side from analytics.
- **AI Assistant / Smart Insights**: chat-style assistant with
  suggested questions. It answers from your verified readings only
  (totals, averages, best/worst plant or location, peak, trend,
  anomalies, summaries), explains solar basics (irradiance,
  efficiency, kW vs kWh) and helps with site tasks (import, verify,
  download, delete, profile, OTP). The built-in engine needs no API
  key and is labelled as such; optionally set `OPENAI_API_KEY` or
  `GEMINI_API_KEY` for an AI summary of aggregate statistics (never
  raw rows), with safe fallback.
- **Expressive menu** (Home, Import, Analytics, Alerts, Prediction,
  AI Assistant, History, FAQs, Profile with avatar), a public
  **/faq** page and a **/profile** page (edit display name, change
  password). Premium light/dark themes with a persistent toggle.
- **Charts**: hand-rolled theme-aware SVG (no CDN) — energy over
  time, plant/location comparison, irradiance-vs-output scatter
  with trend line, and panel efficiency; each with axis labels,
  units, tooltips and a data table. Series are aggregated/capped
  so 20k rows stay fast (`GET /api/charts`).
- **ML prediction**: pure-Python ridge regression (standardised
  OLS, no numpy/scikit-learn needed) trained only on verified
  rows — energy/power from irradiance, temperature, humidity and
  wind. Needs ≥20 usable rows, reports held-out R²/MAE/RMSE, and
  offers a clearly-labelled recent-conditions scenario (not a
  weather forecast). `GET /api/predict/model`, `POST /api/predict`.
- **Alerts**: rule-based checks on verified data — underperforming
  plants (>30% below fleet average), low/dropping efficiency,
  >3σ outliers, missing-data gaps, plants missing on the latest
  date, duplicates — with severity, real numbers, a nav count
  badge, and per-user dismiss/restore persisted in the DB.
  In-app only; no alert emails. `GET /api/alerts`,
  `POST /api/alerts/dismiss`, `POST /api/alerts/restore-all`.
- **Reports**: one-click professional report as **PDF** (KPIs,
  daily bar chart, comparison, insights, alerts), **Excel**
  (Summary/Daily/Plants/Alerts/Readings sheets) or **CSV summary**
  via `GET /api/report?format=pdf|xlsx|csv`.

- **Solar Twin what-if simulator**: sliders for extra panels, tilt,
  dust/soiling, cloud, temperature and cleaning estimate daily/
  monthly energy and ₹ change from your verified average baseline
  (or a manual baseline), with transparent physics-informed
  formulas (cos tilt factor, −0.4%/°C temperature coefficient,
  cloud attenuation) labelled as estimates. `POST /api/simulate`.
- **Carbon + money tracker**: verified energy → CO₂ avoided
  (editable factor, default 0.82 kg/kWh India-grid assumption),
  trees equivalent, homes powered, ₹ saved at your persisted tariff
  (default ₹8/kWh), animated counters and a downloadable PNG
  achievement card. `GET /api/impact`, `GET/POST /api/settings`.
- **Panel health scores**: heuristic 0–100 + grade A–E per plant
  (efficiency vs fleet, energy per unit irradiance, stability,
  completeness) with reasons/actions. `GET /api/health-scores`.
- **Plant map**: stylised hand-rolled SVG India map (no external
  tiles/CSP issues), built-in coordinates for 40+ Indian cities,
  performance-coloured clickable markers; unknown locations listed
  below. `GET /api/map`.
- **Leaderboard + gamification**: medals, badges (Peak Performer,
  Most Efficient, Consistent, Rising Star, Needs Attention),
  good-day streaks and a weekly champion. `GET /api/leaderboard`.
- **Smart recommendations**: ranked actions with estimated
  kWh/₹ gain, effort, confidence and stated method.
  `GET /api/recommendations`.
- **Weather-aware forecast**: server-side Open-Meteo fetch (free,
  no key; cached 1h/city) for plant cities; tomorrow's daylight
  conditions feed your ML model with a ±MAE uncertainty range.
  Graceful honest fallback when unreachable. `GET /api/forecast`.
- **Panel photo analysis**: heuristic visual dust/shading/blur
  estimate (Pillow) with recommendations and history. A photo is
  **not electrical data**; the image is analysed in memory and
  never stored, only the result. `GET/POST /api/photo-analysis`.
- **Voice AI**: microphone questions (Web Speech API, Chrome best)
  into the existing assistant, optional spoken answers with mute.
- **PWA**: installable app (manifest, runtime-generated icons,
  service worker caching only the static shell + offline page —
  never API/private data), install button with instructions
  fallback, theme-color and shortcuts.
- The **Innovate ▾** menu reaches the innovative feature pages;
  the AI Assistant answers health/impact/recommendation/
  leaderboard/simulator/map/photo/voice/install/forecast questions.

### Multi-page website (premium design + dark mode)

Every feature is its own server-rendered page with its own URL,
page header, breadcrumb and active menu state — like a normal
website, not one long dashboard. Dark/light mode toggle is in the
header on every page and remembers your choice.

| Page | URL |
|---|---|
| Home (public) | `/` |
| Dashboard overview (summary + quick links) | `/dashboard` |
| Import | `/import` |
| Analytics | `/analytics` |
| Alerts | `/alerts` |
| ML Prediction | `/prediction` |
| Weather Forecast | `/forecast` |
| Solar Twin | `/twin` |
| Carbon & Money | `/impact` |
| Panel Health | `/panel-health` (`/health` stays the JSON health-check) |
| Plant Map | `/map` |
| Leaderboard | `/leaderboard` |
| Recommendations | `/recommendations` |
| Photo Analysis | `/photo` |
| AI Assistant | `/assistant` |
| Import History | `/history` |
| FAQs (public) | `/faq` |
| Profile | `/profile` |
| Login / Register / Verify / Forgot / Reset | `/login`, `/register`, `/verify`, `/forgot-password`, `/reset-password` |

Old `/dashboard#section` links redirect to the matching page.
Each page loads only its own data; APIs are unchanged.

## Architecture

```mermaid
flowchart TD
    A[Browser] -->|HTTPS| B[Flask web app<br/>webapp/]
    B --> C[Auth: register / OTP / login<br/>DB sessions, CSRF, rate limits]
    B --> D[Import API: upload, preview, confirm]
    D --> E[src/solarpulse pipeline<br/>detect, extract, classify, validate]
    C --> F[(Database<br/>SQLite local / Postgres / MySQL prod)]
    D --> F
    C -->|SMTP| G[Email provider<br/>OTP delivery]
    B --> H[Analytics on verified rows only]
```

- **Backend + frontend**: one Flask service (`webapp/`) serving clean
  server-rendered multi-page website (one page per feature) with
  small vanilla-JS page scripts. No CDN.
- **Database**: SQLAlchemy Core. SQLite by default locally;
  `DATABASE_URL` switches to PostgreSQL or MySQL in production.
- **Email**: real SMTP from environment variables (see below).

> **GitHub Pages cannot run this app.** Pages serves static files only —
> no backend, database, sessions or OTP email. GitHub hosts the code;
> a service such as Render/Railway/Fly runs it. See
> [DEPLOYMENT.md](DEPLOYMENT.md).

## Run locally (Windows PowerShell)

```powershell
cd SolarPulse-Analytics
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned   # one-time, if scripts are blocked
.\scripts\setup.ps1     # creates .venv, installs requirements, creates .env
# Edit .env: set SECRET_KEY and SMTP_* (see table below).
# For local testing without SMTP only, set SOLARPULSE_DEV_OTP_LOG=true
# in .env and OTP codes will print in the server console (dev only).
.\scripts\test.ps1      # compile check + 63 tests
.\scripts\run.ps1       # http://localhost:5000
```

Then open <http://localhost:5000>, create an account, verify the emailed
code, log in, and import a file from the dashboard.

CLI (same pipeline, no account needed):

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m solarpulse.cli sample_data\solar_readings.csv --verify --analytics
```

`sample_data/` contains test fixtures used by the automated tests; the
website itself contains no sample/demo data.

## Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `SECRET_KEY` | Production | Long random string; session/OTP hashing |
| `DATABASE_URL` | Production | e.g. `postgresql+psycopg://...` or `mysql+pymysql://...` (default local SQLite) |
| `SMTP_HOST` / `SMTP_PORT` | For OTP email | e.g. `smtp.gmail.com` / `587` |
| `SMTP_USERNAME` / `SMTP_PASSWORD` | For OTP email | SMTP login (Gmail: use an **App Password**) |
| `SMTP_FROM` | For OTP email | From address shown to users |
| `SMTP_TLS` | No (default true) | STARTTLS on port 587 (465 uses SSL) |
| `BREVO_API_KEY` | On Render free tier | Brevo v3 API key; when set, OTP email uses Brevo's HTTPS API instead of SMTP (Render free services block outbound SMTP ports) |
| `EMAIL_FROM` | With Brevo | Verified Brevo sender address |
| `EMAIL_FROM_NAME` | No | Sender display name (default `SolarPulse Analytics`) |
| `COOKIE_SECURE` | Production (`true`) | Secure session cookie over HTTPS |
| `SESSION_DAYS` | No (7) | Session lifetime |
| `OTP_EXPIRY_MINUTES` / `OTP_MAX_ATTEMPTS` / `OTP_RESEND_COOLDOWN_SECONDS` | No (10 / 5 / 60) | OTP policy |
| `SOLARPULSE_MAX_UPLOAD_MB` | No (25) | Upload size limit |
| `SOLARPULSE_DEV_OTP_LOG` | **Dev only** | Log OTPs to console instead of emailing |
| `TESSERACT_CMD` | No | Path to Tesseract OCR executable |

See `.env.example`. Never commit `.env` or real secrets.

### SMTP setup examples (instructions only)
- **Gmail**: enable 2-Step Verification, create an *App Password*, then
  `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`,
  `SMTP_USERNAME=<your Gmail>`, `SMTP_PASSWORD=<app password>`,
  `SMTP_FROM=<your Gmail>`.
- **Brevo / Resend / Mailgun**: create an account, verify a sender,
  and copy the SMTP host/username/password they provide.

## Project structure

```
SolarPulse-Analytics/
├── run_web.py               # web app entry point (gunicorn/waitress target)
├── webapp/                  # Flask app: auth, dashboard, API, templates, static
├── src/solarpulse/          # import pipeline (detect/extract/classify/validate/analytics)
├── scripts/                 # PowerShell: setup.ps1 / run.ps1 / test.ps1
├── tests/                   # 24 pipeline tests + 39 web/feature tests
├── sample_data/             # test fixtures only (not shown in the website)
├── tools/generate_samples.py
├── docs/ARCHITECTURE.md
├── render.yaml  Procfile  Dockerfile
├── requirements.txt         # pinned web app dependencies
├── requirements-optional.txt# Parquet / OCR / scikit-learn extras
└── DEPLOYMENT.md
```

## Tests

```powershell
.\scripts\test.ps1
```

63 tests: the original 24 pipeline tests plus 39 web/feature tests covering
register, OTP verify, login, me, logout, wrong/expired OTP,
unverified-login block, duplicate email, weak password, forgot/reset,
email-not-configured errors, unauthenticated API blocked, CSRF, upload,
preview, confirm, analytics/history, second-user isolation, Brevo HTTPS
email, charts, ML prediction, reports, alerts, the Solar Twin simulator,
carbon/money impact, panel health, plant map, leaderboard,
recommendations, weather forecast, panel photo analysis, PWA assets,
voice assistant controls, dark mode, and the multi-page website structure
(every page loads for a logged-in user, protected pages redirect to login,
and old `/dashboard#section` links redirect to the matching page).
Tests inject a fake mailer to capture codes like an inbox would;
production sends real email (Brevo HTTPS API when `BREVO_API_KEY` is set,
otherwise SMTP).

## Limitations (honest)

- Live OTP email requires **your** email credentials set on the host:
  a Brevo API key + verified sender (required on Render's free tier,
  which blocks SMTP ports) or SMTP credentials elsewhere.
- OCR needs the Tesseract program installed on the server; without it,
  images are previewed/classified and OCR is reported unavailable.
- Parquet/legacy XLS/scikit-learn are optional extras
  (`requirements-optional.txt`); absence degrades gracefully.
- Rate limiting is per-process; add proxy/WAF limits for large scale.
- Free-tier hosts may sleep and wipe local SQLite — use a managed
  Postgres/MySQL `DATABASE_URL` in production.
