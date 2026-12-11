<#
.SYNOPSIS
    Opens the DeskAgent desktop app (no console window).
.EXAMPLE
    .\scripts\start.ps1
    .\scripts\start.ps1 -Console     # keep a console open to see any error messages
#>
param([switch]$Console)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$pythonw = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $python)) {
    Write-Host "Virtual environment missing. Run .\scripts\setup.ps1 first." -ForegroundColor Red
    exit 1
}

if ($Console -or -not (Test-Path $pythonw)) {
    & $python -m deskagent app
    exit $LASTEXITCODE
}
Start-Process -FilePath $pythonw -ArgumentList "-m", "deskagent", "app" -WorkingDirectory $ProjectRoot
