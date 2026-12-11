<#
.SYNOPSIS
    Runs the DeskAgent test suite with the project's virtual environment.
.EXAMPLE
    .\scripts\run_tests.ps1
    .\scripts\run_tests.ps1 -Windows     # only the tests that need a real Windows desktop
    .\scripts\run_tests.ps1 -Desktop     # real mouse/keyboard tests (Notepad, Explorer). Close Notepad first
                                         # and don't touch the mouse or keyboard for about a minute.
#>
param([switch]$Windows, [switch]$Desktop)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "Virtual environment missing. Run .\scripts\setup.ps1 first." -ForegroundColor Red
    exit 1
}
if ($Desktop) {
    Write-Host "Real desktop tests: Notepad and File Explorer will open. Hands off the mouse and keyboard." -ForegroundColor Yellow
    & $VenvPython -m pytest -m desktop -v
} elseif ($Windows) {
    & $VenvPython -m pytest -m "windows and not desktop" -v
} else {
    & $VenvPython -m pytest
}
exit $LASTEXITCODE
