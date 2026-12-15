<#
.SYNOPSIS
    Builds DeskAgent for Windows: a folder with DeskAgent.exe, a portable .zip and DeskAgent-Setup-<version>.exe.

.DESCRIPTION
    1. Runs the test suite (skip with -SkipTests).
    2. Builds dist\DeskAgent\ with PyInstaller (DeskAgent.exe + deskagent-cli.exe; Python is inside, so the
       target PC needs no Python).
    3. Checks the build: version, database set-up and the health check including the browser, using a
       temporary data folder and a test credential name (your real data and keys are not touched).
    4. Makes dist\DeskAgent-<version>-portable.zip.
    5. Makes dist\DeskAgent-Setup-<version>.exe with Inno Setup (installed with winget if missing).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\build_release.ps1
    powershell -ExecutionPolicy Bypass -File .\scripts\build_release.ps1 -SkipTests -SkipInstaller
#>
[CmdletBinding()]
param(
    [switch]$SkipTests,
    [switch]$SkipInstaller,
    # On GitHub's build server: no desktop, no browser profile, no Credential Manager for this user, so the health
    # check that needs them is skipped there (it still runs on your PC). 20.0.4: this check stopped every release.
    [switch]$OnBuildServer
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($Message) { Write-Host "`n==> $Message" -ForegroundColor Cyan }
function Fail($Message) { Write-Host "`nBUILD FAILED: $Message" -ForegroundColor Red; exit 1 }
function Find-Iscc {
    # any Inno Setup version, installed for everyone or just for this user
    $roots = @(${env:ProgramFiles(x86)}, $env:ProgramFiles, (Join-Path $env:LOCALAPPDATA "Programs")) | Where-Object { $_ }
    foreach ($root in $roots) {
        $found = Get-ChildItem -Path $root -Directory -Filter "Inno Setup*" -ErrorAction SilentlyContinue |
                 ForEach-Object { Join-Path $_.FullName "ISCC.exe" } | Where-Object { Test-Path $_ } | Select-Object -First 1
        if ($found) { return $found }
    }
    return $null
}

$py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Step "Setting up the development environment first"
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\setup.ps1") -SkipTests
    if ($LASTEXITCODE -ne 0) { Fail "Setup failed." }
}

if (-not $SkipTests) {
    Step "Running the test suite"
    & $py -m pytest -q
    if ($LASTEXITCODE -ne 0) { Fail "Tests failed; nothing was built." }
}

Step "Installing the build tool (PyInstaller)"
& $py -m pip install "pyinstaller>=6.10,<7" --quiet
if ($LASTEXITCODE -ne 0) { Fail "Could not install PyInstaller." }

$version = (& $py -c "import deskagent; print(deskagent.__version__)").Trim()
Write-Host "Version $version"
& $py (Join-Path $Root "packaging\make_version_info.py")
if ($LASTEXITCODE -ne 0) { Fail "Could not write the version information." }

Step "Building dist\DeskAgent (this takes a few minutes)"
$dist = Join-Path $Root "dist"
if (Test-Path (Join-Path $dist "DeskAgent")) { Remove-Item (Join-Path $dist "DeskAgent") -Recurse -Force }
& $py -m PyInstaller --noconfirm --clean --log-level WARN --distpath $dist --workpath (Join-Path $Root "build\pyinstaller") (Join-Path $Root "packaging\deskagent.spec")
if ($LASTEXITCODE -ne 0) { Fail "PyInstaller failed (see the messages above)." }
$cli = Join-Path $dist "DeskAgent\deskagent-cli.exe"
$app = Join-Path $dist "DeskAgent\DeskAgent.exe"
if (-not ((Test-Path $cli) -and (Test-Path $app))) { Fail "The .exe files were not created." }

Step "Checking the build with a temporary data folder"
$check = Join-Path $env:TEMP ("deskagent-buildcheck-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
$saved = @{ data = $env:DESKAGENT_DATA_DIR; ws = $env:DESKAGENT_WORKSPACE_DIR; kr = $env:DESKAGENT_KEYRING_SERVICE }
$env:DESKAGENT_DATA_DIR = Join-Path $check "data"
$env:DESKAGENT_WORKSPACE_DIR = Join-Path $check "workspace"
$env:DESKAGENT_KEYRING_SERVICE = "DeskAgentBuildCheck"
try {
    $shown = (& $cli version) -join " "
    if ($shown -notmatch [regex]::Escape($version)) { Fail "deskagent-cli.exe reports '$shown', expected $version." }
    & $cli init
    if ($LASTEXITCODE -ne 0) { Fail "The built app could not create its database." }
    if ($OnBuildServer) {
        Write-Host "Build server: the health check that needs a desktop, a browser and Credential Manager is skipped."
    } else {
        & $cli doctor --browser
        if ($LASTEXITCODE -ne 0) { Fail "The built app's health check found problems (see above)." }
    }
} finally {
    $env:DESKAGENT_DATA_DIR = $saved.data
    $env:DESKAGENT_WORKSPACE_DIR = $saved.ws
    $env:DESKAGENT_KEYRING_SERVICE = $saved.kr
    Remove-Item $check -Recurse -Force -ErrorAction SilentlyContinue
}

Step "Making the portable zip"
$portable = Join-Path $dist "DeskAgent-$version-portable.zip"
if (Test-Path $portable) { Remove-Item $portable -Force }
Compress-Archive -Path (Join-Path $dist "DeskAgent") -DestinationPath $portable
Write-Host "Portable: $portable"

if (-not $SkipInstaller) {
    Step "Making the installer (Inno Setup)"
    $iscc = Find-Iscc
    if (-not $iscc) {
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            Fail "Inno Setup is not installed and winget is not available. Install Inno Setup from https://jrsoftware.org/isdl.php and run this again (or use -SkipInstaller)."
        }
        Write-Host "Installing Inno Setup with winget..."
        & winget install --id JRSoftware.InnoSetup -e --source winget --accept-package-agreements --accept-source-agreements --silent
        $iscc = Find-Iscc
        if (-not $iscc) { Fail "Inno Setup could not be installed. Install it from https://jrsoftware.org/isdl.php." }
    }
    & $iscc "/DAppVersion=$version" "/DSourceDir=$(Join-Path $dist 'DeskAgent')" "/O$dist" (Join-Path $Root "packaging\deskagent.iss")
    if ($LASTEXITCODE -ne 0) { Fail "Inno Setup failed (see above)." }
}

Write-Host "`nBuild complete." -ForegroundColor Green
Get-ChildItem $dist -File | ForEach-Object { Write-Host ("  {0}  ({1:N0} MB)" -f $_.FullName, ($_.Length / 1MB)) }
Write-Host "Install on any Windows 10/11 PC by running DeskAgent-Setup-$version.exe (no Python needed)."
