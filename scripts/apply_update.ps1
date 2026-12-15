<#
.SYNOPSIS
    One command per update: put a new DeskAgent zip into this folder, push it to GitHub and tag it. GitHub then
    builds the release, and every PC with DeskAgent installs it by itself (or at once with /update now).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File C:\Projects\ai-desktop-agent\scripts\apply_update.ps1 "$env:USERPROFILE\Downloads\ai-desktop-agent-v20.1.1.zip"

.NOTES
    Nothing is installed on this PC by this script: the PCs update themselves from the GitHub release, which is
    the test that self-update works. Your .env, .venv and data are never touched or uploaded.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)][string]$Zip
)

# Git writes ordinary progress to its error stream; Windows PowerShell 5.1 would stop on that under "Stop", so
# every git step is checked by its exit code instead.
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
function Step($Message) { Write-Host "`n==> $Message" -ForegroundColor Cyan }
function Fail($Message) { Write-Host "`nUPDATE NOT PUBLISHED: $Message" -ForegroundColor Red; exit 1 }

if (-not (Test-Path $Zip)) { Fail "The zip was not found: $Zip" }
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail "Git is not installed (winget install --id Git.Git -e)." }
Set-Location $Root
git rev-parse --is-inside-work-tree *> $null
if ($LASTEXITCODE -ne 0) { Fail "$Root is not a Git folder. Do the one-time GitHub set-up first (see README, Publishing)." }
$origin = (git remote get-url origin) 2>$null
if (-not $origin) { Fail "This folder has no GitHub remote (git remote add origin https://github.com/<you>/Desktop-Agent.git)." }

Step "Unpacking $(Split-Path $Zip -Leaf)"
$temp = Join-Path $env:TEMP ("deskagent-update-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
try { Expand-Archive -Path $Zip -DestinationPath $temp -Force -ErrorAction Stop }
catch { Fail "The zip could not be unpacked: $($_.Exception.Message)" }
$init = Join-Path $temp "deskagent\__init__.py"
if (-not (Test-Path $init)) { Remove-Item $temp -Recurse -Force; Fail "That zip is not a DeskAgent source zip." }
$version = ([regex]::Match((Get-Content $init -Raw), '__version__ = "(.+?)"')).Groups[1].Value
if (-not $version) { Remove-Item $temp -Recurse -Force; Fail "The version could not be read from the zip." }
git rev-parse -q --verify "refs/tags/v$version" *> $null
if ($LASTEXITCODE -eq 0) { Remove-Item $temp -Recurse -Force; Fail "v$version is already published. Use the newer zip." }
Write-Host "Version $version"

Step "Copying the new files into $Root"
robocopy $temp $Root /E /NFL /NDL /NJH /NJS /XD .git .venv dist build /XF .env | Out-Null
if ($LASTEXITCODE -ge 8) { Remove-Item $temp -Recurse -Force; Fail "Copying failed (robocopy code $LASTEXITCODE)." }
Remove-Item $temp -Recurse -Force

Step "Saving it in Git"
git add -A
if (git status --porcelain | Select-String -Pattern '(\s|/)\.env$') { git reset -q; Fail ".env would be uploaded. Check .gitignore." }
git commit -m "DeskAgent $version" | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "Nothing to save (git commit failed)." }

Step "Sending it to GitHub and tagging v$version"
git push
if ($LASTEXITCODE -ne 0) { Fail "git push failed (sign in to GitHub when asked, then run this again)." }
git tag "v$version"
git push origin "v$version"
if ($LASTEXITCODE -ne 0) { Fail "Pushing the tag failed." }

$repo = ($origin -replace '\.git$', '') -replace '^git@github\.com:', 'https://github.com/'
Write-Host "`nDone. GitHub is now building DeskAgent $version (20-30 minutes):" -ForegroundColor Green
Write-Host "  $repo/actions"
Write-Host "When it shows a green tick, both PCs install it by themselves, or send /update now to each."
