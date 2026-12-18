# 🚀 Deploying SolarPulse Analytics

SolarPulse is now a **real web application** with accounts, email OTP
verification, sessions and a database. That has one important
consequence:

> **GitHub Pages alone cannot run this website.** Pages only serves
> static files — it cannot run a backend, store users/sessions, or send
> OTP emails. **GitHub hosts the code; a backend host runs the app.**
> This repo includes a Render Blueprint (`render.yaml`), a `Procfile`
> and a `Dockerfile`, so deployment is: push to GitHub → connect the
> repo to Render (or Railway/Fly) → set environment variables → done.

## Step 1 — Push the code to GitHub (Windows PowerShell)

Create an empty repository on GitHub (e.g. `SolarPulse-Analytics`, no
auto README), then from the project folder:

```powershell
cd SolarPulse-Analytics
git init
git add .
git commit -m "SolarPulse Analytics: real-auth web app + universal data import"
git branch -M main
git remote add origin https://github.com/<username>/SolarPulse-Analytics.git
git push -u origin main
```

`.env`, databases and `.venv` are git-ignored — never commit secrets.

## Step 2 — Create a production database

Free/cheap managed Postgres options: Render Postgres, Neon, Supabase.
Copy its connection string; you will set it as `DATABASE_URL`
(the app accepts `postgres://`, `postgresql://` and `mysql://` URLs and
normalises the driver automatically). Do **not** rely on SQLite on a
free host — its disk is ephemeral and accounts would be wiped.

## Step 3 — Set up OTP email (Brevo HTTPS API on Render free tier)

> **Render free web services block outbound SMTP ports 25, 465 and
> 587**, so Gmail SMTP cannot send OTPs from a free Render service.
> Use Brevo's HTTPS API instead (free plan, 300 emails/day):
>
> 1. Sign up at brevo.com (free, no card).
> 2. **Settings → Senders, Domains & Dedicated IPs → Senders** →
>    add your email address and click the verification link Brevo
>    sends you.
> 3. **Settings → SMTP & API → API Keys** → generate a v3 API key
>    (`xkeysib-...`). Copy it once; never commit it.
> 4. On Render set `BREVO_API_KEY` to that key and `EMAIL_FROM` to
>    your verified sender email. The app prefers Brevo whenever
>    `BREVO_API_KEY` is set.
>
> SMTP (below) still works on paid Render instances and locally.

Registration and password reset send real codes by email, so the host
needs working SMTP credentials **that you provide**:

- **Gmail**: enable 2-Step Verification → create an *App Password* →
  host `smtp.gmail.com`, port `587`, username/from = your Gmail,
  password = the App Password.
- **Brevo / Resend / Mailgun**: verify a sender domain/address and copy
  the SMTP host, username and password from their dashboard.

Without SMTP the site runs, but registration honestly returns
"email service not configured" instead of pretending to send a code.

## Step 4 — Deploy on Render (Blueprint)

1. Sign in to [Render](https://render.com) → **New → Blueprint**.
2. Connect your GitHub account and select the `SolarPulse-Analytics`
   repository. Render reads `render.yaml` automatically.
3. When prompted, fill in the secret env vars:
   `DATABASE_URL`, `SMTP_HOST`, `SMTP_USERNAME`, `SMTP_PASSWORD`,
   `SMTP_FROM` (`SECRET_KEY` is generated for you;
   `COOKIE_SECURE=true` is preset).
4. Click **Apply**. Render installs `requirements.txt` and starts:
   `gunicorn run_web:app --bind 0.0.0.0:$PORT ...`
5. When the deploy is green, open the service URL
   (`https://solarpulse-analytics.onrender.com` or similar), create an
   account, and check the OTP email arrives.

Every future `git push` to `main` redeploys automatically.

### Alternatives
- **Railway / Fly.io / any Docker host**: use the included `Dockerfile`
  or `Procfile`; set the same env vars and expose `$PORT`.
- **Your own Windows machine / VPS**: `.\scripts\setup.ps1`, fill
  `.env`, then `.\scripts\run.ps1` (or
  `.\.venv\Scripts\waitress-serve.exe --port=5000 run_web:app`).

## Environment variables (host)

| Variable | Value |
|---|---|
| `SECRET_KEY` | Long random string (Render Blueprint generates one) |
| `DATABASE_URL` | Managed Postgres/MySQL connection string |
| `SMTP_HOST`, `SMTP_PORT` | e.g. `smtp.gmail.com`, `587` |
| `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` | Your SMTP credentials / sender |
| `SMTP_TLS` | `true` |
| `COOKIE_SECURE` | `true` (HTTPS) |
| `SOLARPULSE_DEV_OTP_LOG` | **Never set in production** (dev-only OTP logging) |

## Troubleshooting

| Problem | Fix |
|---|---|
| Registration says "email service not configured" | Set `SMTP_HOST` and `SMTP_FROM` (plus username/password) on the host and redeploy. |
| OTP email never arrives | Check spam; verify the App Password / sender; check host logs for `SMTP send failed`. |
| Accounts disappear after redeploy | You are on ephemeral SQLite — set a managed `DATABASE_URL`. |
| Login loops / session not kept | `COOKIE_SECURE=true` requires HTTPS; keep it `false` only for localhost. |
| Build fails installing packages | Ensure Python 3.11+ (`PYTHON_VERSION` is pinned in `render.yaml`). |


## Optional: AI summary for Smart Insights

Smart Insights and the help box work with no API key. If you set
`OPENAI_API_KEY` or `GEMINI_API_KEY` on the host, the dashboard adds
an AI-written summary of *aggregate statistics only* (no raw rows or
personal data are sent); any provider failure falls back to the
built-in insights. Never commit these keys.
