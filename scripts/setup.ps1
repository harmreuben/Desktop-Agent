<#
.SYNOPSIS
    One-step setup (and update) for DeskAgent on Windows.

.DESCRIPTION
    Finds Python 3.12 (or 3.11), creates .venv, installs dependencies,
    creates .env from .env.example if missing, initialises the database,
    runs the health check and the full test suite.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
#>
[CmdletBinding()]
param(
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

function Write-Step($Message) { Write-Host "`n==> $Message" -ForegroundColor Cyan }
function Fail($Message) { Write-Host "`nSETUP FAILED: $Message" -ForegroundColor Red; exit 1 }

# ---------- 1. Find a suitable Python ----------
Write-Step "Looking for Python 3.12 or 3.11"
$PythonExe = $null
$PythonArgs = @()
foreach ($candidate in "py|-3.12", "py|-3.11", "python|") {
    $parts = $candidate.Split("|")
    $exe = $parts[0]
    $pyArgs = @()
    if ($parts[1]) { $pyArgs = @($parts[1]) }
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
    try {
        $ver = & $exe @pyArgs -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    } catch { continue }
    if ($LASTEXITCODE -eq 0 -and "$ver" -match '^3\.(1[1-9])$') {
        $PythonExe = $exe
        $PythonArgs = $pyArgs
        Write-Host "Using Python $ver ($exe $($pyArgs -join ' '))"
        break
    }
}
if (-not $PythonExe) {
    Fail "Python 3.11 or newer was not found. Install Python 3.12 from https://www.python.org/downloads/windows/ (tick 'Add python.exe to PATH') and run this script again."
}

# ---------- 2. Virtual environment ----------
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Step "Creating virtual environment (.venv)"
    & $PythonExe @PythonArgs -m venv .venv
    if ($LASTEXITCODE -ne 0) { Fail "Could not create the virtual environment." }
} else {
    Write-Step "Virtual environment already exists"
}

# ---------- 3. Dependencies ----------
Write-Step "Installing dependencies"
& $VenvPython -m pip install --upgrade pip --quiet
if ($LASTEXITCODE -ne 0) { Fail "pip upgrade failed." }
& $VenvPython -m pip install -r requirements-dev.txt --quiet
if ($LASTEXITCODE -ne 0) { Fail "Dependency installation failed. Check your internet connection." }

# ---------- 4. Settings file ----------
if (-not (Test-Path ".env")) {
    Write-Step "Creating .env from .env.example"
    Copy-Item ".env.example" ".env"
} else {
    Write-Step ".env already exists (left unchanged)"
}

# ---------- 5. Database ----------
Write-Step "Initialising data folder and database"
& $VenvPython -m deskagent init
if ($LASTEXITCODE -ne 0) { Fail "Initialisation failed. See the message above." }

# ---------- 6. Health check ----------
Write-Step "Running health check"
& $VenvPython -m deskagent doctor
if ($LASTEXITCODE -ne 0) { Fail "Health check reported problems (see above)." }

# ---------- 7. Tests ----------
if (-not $SkipTests) {
    Write-Step "Running the test suite"
    & $VenvPython -m pytest
    if ($LASTEXITCODE -ne 0) { Fail "Some tests failed. Send me the output above." }
}

Write-Host "`nSetup complete. Everything passed." -ForegroundColor Green
Write-Host "Open the app with:  .\scripts\start.ps1"
Write-Host "Activate the environment in new terminals with:  .\.venv\Scripts\Activate.ps1"
