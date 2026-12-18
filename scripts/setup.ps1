# SolarPulse Analytics - one-time setup (Windows PowerShell)
# Usage:  .\scripts\setup.ps1
# If scripts are blocked, run once:
#   Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

Write-Host "== SolarPulse Analytics setup ==" -ForegroundColor Cyan
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "Python was not found. Install Python 3.11+ from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then re-run." -ForegroundColor Red
    exit 1
}
python --version
if (-not (Test-Path ".venv")) {
    Write-Host "Creating virtual environment (.venv)..."
    python -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install --upgrade pip
Write-Host "Installing web app requirements..."
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env - set SECRET_KEY and SMTP_* values there (see README)." -ForegroundColor Yellow
    Write-Host "For local testing without SMTP you may set SOLARPULSE_DEV_OTP_LOG=true in .env (dev only)." -ForegroundColor Yellow
}
Write-Host ""
Write-Host "Setup complete. Next steps:" -ForegroundColor Green
Write-Host "  .\scripts\test.ps1    # full test suite"
Write-Host "  .\scripts\run.ps1     # web app at http://localhost:5000"
