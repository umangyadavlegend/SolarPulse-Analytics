# Launch the SolarPulse Analytics web application (Windows PowerShell)
# Usage:  .\scripts\run.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Virtual environment not found. Run .\scripts\setup.ps1 first." -ForegroundColor Red
    exit 1
}
Write-Host "Starting SolarPulse Analytics at http://localhost:5000  (Ctrl+C to stop)" -ForegroundColor Cyan
.\.venv\Scripts\python.exe run_web.py
