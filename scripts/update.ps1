<#
    Update DeskAgent from the newest ai-desktop-agent-v*.zip in your Downloads folder.

    1. Unpacks the zip into a fresh temporary folder (never straight over your project).
    2. Copies every file into the project with robocopy, which reports anything it could not write.
    3. Checks that every file from the zip is really in the project; if any is missing or blocked, it stops
       and lists them (nothing is built from a half-updated folder).
    4. Runs setup, builds the installer and opens it.

    Your .venv, .env, data, settings and keys are never touched.
    Started by Settings -> General -> "Update from Downloads", or by double-clicking "Update DeskAgent.cmd".
#>
param([string]$Project = "C:\Projects\ai-desktop-agent")
$ErrorActionPreference = "Stop"
function Fail($message) {
    Write-Host "`n$message" -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

$zip = Get-ChildItem "$env:USERPROFILE\Downloads\ai-desktop-agent-v*.zip" -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $zip) { Fail "No ai-desktop-agent-v*.zip found in Downloads." }
Write-Host "Updating from $($zip.Name) ($([math]::Round($zip.Length / 1KB)) KB) into $Project" -ForegroundColor Cyan

# 1. Unpack into a fresh folder
$fresh = Join-Path $env:TEMP ("deskagent-update-" + [IO.Path]::GetFileNameWithoutExtension($zip.Name))
if (Test-Path $fresh) { Remove-Item $fresh -Recurse -Force }
try { Expand-Archive -Path $zip.FullName -DestinationPath $fresh -Force }
catch { Fail "The zip could not be unpacked ($($_.Exception.Message)). Download it again." }
if (-not (Test-Path "$fresh\scripts\setup.ps1")) { Fail "The zip is incomplete. Download it again." }

Write-Host "DeskAgent will close now and reopen from the new installer." -ForegroundColor Yellow
Start-Sleep -Seconds 3
Get-Process DeskAgent -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 1

# 2. Copy everything over (robocopy exit codes 0-7 mean success; 8 and above mean some files failed)
New-Item -ItemType Directory -Force -Path $Project | Out-Null
robocopy $fresh $Project /E /R:2 /W:2 /NP /NFL /NDL /NJH | Out-Host
if ($LASTEXITCODE -ge 8) { Write-Host "robocopy reported errors (code $LASTEXITCODE): see above." -ForegroundColor Red }

# 3. Check every file arrived
$missing = @()
Get-ChildItem $fresh -Recurse -File | ForEach-Object {
    $relative = $_.FullName.Substring($fresh.Length).TrimStart('\')
    $target = Join-Path $Project $relative
    if (-not (Test-Path -LiteralPath $target)) { $missing += $relative }
    elseif ((Get-Item -LiteralPath $target -Force).Length -ne $_.Length) { $missing += "$relative (different size)" }
}
if ($missing.Count -gt 0) {
    Write-Host "`nThese files did not arrive in $Project :" -ForegroundColor Red
    $missing | Select-Object -First 30 | ForEach-Object { Write-Host "  $_" }
    Write-Host "`nSomething is blocking or removing them. Check Windows Security -> Virus & threat protection ->" -ForegroundColor Yellow
    Write-Host "Protection history, and whether the files are open or read-only. A full copy is in:" -ForegroundColor Yellow
    Write-Host "  $fresh" -ForegroundColor Yellow
    Fail "Update stopped before building, so nothing half-updated was installed."
}
Write-Host "All $((Get-ChildItem $fresh -Recurse -File).Count) files are in place." -ForegroundColor Green

# 4. Setup and build
Set-Location $Project
& powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup.ps1
Write-Host "Building the installer (a few minutes)..." -ForegroundColor Cyan
& powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_release.ps1 -SkipTests
if ($LASTEXITCODE -ne 0) { Fail "BUILD FAILED. Send Claude the text above." }
$setup = Get-ChildItem "$Project\dist\DeskAgent-Setup-*.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
Write-Host "Opening $($setup.Name)" -ForegroundColor Green
Start-Process $setup.FullName
Remove-Item $fresh -Recurse -Force -ErrorAction SilentlyContinue
