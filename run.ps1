<#
.SYNOPSIS
    One-command local startup for SentinelVoice (Windows PowerShell).
#>
param(
    [switch]$SkipInstall,
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "[SentinelVoice] Creating Python virtual environment..."
    python -m venv .venv
}

if (-not $SkipInstall) {
    Write-Host "[SentinelVoice] Installing pinned Python dependencies..."
    .\.venv\Scripts\python.exe -m pip install -q -r requirements.txt
}

if (-not (Test-Path "frontend\dist\index.html")) {
    Write-Host "[SentinelVoice] Building React dashboard..."
    Push-Location frontend
    if (-not (Test-Path "node_modules")) {
        npm install
    }
    npm run build
    Pop-Location
}

Write-Host "[SentinelVoice] Starting FastAPI + Dashboard on http://127.0.0.1:$Port"
.\.venv\Scripts\uvicorn.exe src.api.app:app --host 127.0.0.1 --port $Port
