# One-command Hackathon & Recruiter Demo Launcher (Windows PowerShell)
param(
    [switch]$ResetDemo,
    [int]$ApiPort = 8000,
    [int]$UiPort = 5173
)

$ErrorActionPreference = "Stop"
if ($env:MACHINASENSE_DATABASE_URL) { throw "Refusing demo startup with an inherited database URL; unset MACHINASENSE_DATABASE_URL first." }
if (-not $env:MACHINASENSE_DEMO_PASSWORD) { throw "Set a unique local demo password before launching." }
if ($ResetDemo -and (Test-Path "artifacts/demo_v05.db")) {
    Remove-Item "artifacts/demo_v05.db*" -Force
    Write-Host "Reset artifacts/demo_v05.db"
}

$env:MACHINASENSE_ENV = "local"
$env:MACHINASENSE_JWT_SECRET = if ($env:MACHINASENSE_JWT_SECRET) { $env:MACHINASENSE_JWT_SECRET } else { "local-demo-only-secret-change-in-prod-32b!" }
$env:MACHINASENSE_SEED_DEMO = "1"
$env:VITE_API_PROXY_TARGET = "http://127.0.0.1:$ApiPort"

Write-Host "1) Starting MachinaSense-X v1.0.0-rc4 API on http://127.0.0.1:$ApiPort (demo_org / demo_admin)..."
Start-Process -NoNewWindow -FilePath ".venv/Scripts/uvicorn.exe" -ArgumentList "machinasense.serving.platform_api:create_platform_app_from_env","--factory","--host","127.0.0.1","--port","$ApiPort"

Write-Host "2) Starting React Command Center on http://127.0.0.1:$UiPort..."
Push-Location frontend
if (-not (Test-Path "node_modules")) { npm ci }
.\node_modules\.bin\vite.cmd --host 127.0.0.1 --port $UiPort --strictPort
Pop-Location
