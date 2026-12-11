<#
.SYNOPSIS
    Builds an installer kit (one .zip) from this PC, to carry DeskAgent to another computer.

.DESCRIPTION
    The kit contains the DeskAgent code and "Install DeskAgent.cmd". It never contains your
    .env, the .venv, Git history, or any keys. With -WithBackup it also contains a backup of your
    settings, task history and workspace files; the installer offers to restore it.

    On the other PC: unzip the kit, double-click "Install DeskAgent.cmd".

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\make_installer.ps1
    powershell -ExecutionPolicy Bypass -File .\scripts\make_installer.ps1 -WithBackup
    powershell -ExecutionPolicy Bypass -File .\scripts\make_installer.ps1 -WithBackup -NoFiles
#>
[CmdletBinding()]
param(
    [string]$OutDir = (Join-Path $env:USERPROFILE "Downloads"),
    [switch]$WithBackup,
    [switch]$NoFiles
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "Run .\scripts\setup.ps1 first." -ForegroundColor Red
    exit 1
}
$version = (& $python -c "import deskagent; print(deskagent.__version__)").Trim()
$stamp = Get-Date -Format "yyyy-MM-dd"
$name = "DeskAgent-installer-$version-$stamp"
$staging = Join-Path $env:TEMP $name
if (Test-Path $staging) { Remove-Item $staging -Recurse -Force }
New-Item -ItemType Directory -Path $staging | Out-Null

Write-Host "==> Copying the code" -ForegroundColor Cyan
& robocopy $ProjectRoot (Join-Path $staging "DeskAgent") /E /XD ".venv" ".git" "__pycache__" ".pytest_cache" /XF ".env" "*.pyc" "*.db" /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Host "Copy failed." -ForegroundColor Red; exit 1 }

if ($WithBackup) {
    Write-Host "==> Backing up your settings and history" -ForegroundColor Cyan
    $backupArgs = @("-m", "deskagent", "backup", "create", "--to", (Join-Path $staging "DeskAgent\DeskAgent-backup-$stamp.zip"))
    if ($NoFiles) { $backupArgs += "--no-files" }
    & $python @backupArgs
    if ($LASTEXITCODE -ne 0) { Write-Host "Backup failed." -ForegroundColor Red; exit 1 }
}

$zip = Join-Path $OutDir "$name.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Write-Host "==> Creating $zip" -ForegroundColor Cyan
Compress-Archive -Path (Join-Path $staging "DeskAgent") -DestinationPath $zip
Remove-Item $staging -Recurse -Force

Write-Host "`nInstaller kit ready: $zip" -ForegroundColor Green
Write-Host "On the other PC: unzip it, open the DeskAgent folder and double-click 'Install DeskAgent.cmd'."
if ($WithBackup) {
    Write-Host "The kit contains your task history and files. Keep it private, like any personal backup." -ForegroundColor Yellow
}
