# Run the full test suite + compile check (Windows PowerShell)
# Usage:  .\scripts\test.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$python = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "No .venv found - run .\scripts\setup.ps1 first (web tests need Flask/SQLAlchemy)." -ForegroundColor Red
    exit 1
}
Write-Host "== Compile check ==" -ForegroundColor Cyan
& $python -m compileall -q run_web.py src webapp tests tools
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "== Unit + web tests ==" -ForegroundColor Cyan
$env:PYTHONPATH = "src"
& $python -m unittest discover -s tests -v
exit $LASTEXITCODE
