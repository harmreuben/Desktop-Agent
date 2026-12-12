<#
.SYNOPSIS
    Publishes a DeskAgent release on GitHub from this PC (use this if the GitHub Actions release does not run).

.DESCRIPTION
    Every PC running DeskAgent checks GitHub for the newest release and updates itself. Normally pushing a tag
    (git tag v3.0.1; git push origin v3.0.1) makes GitHub build and publish the release by itself
    (.github\workflows\release.yml). This script does the same on this PC:
      1. Checks your code is committed and pushed, and that the version is not released yet.
      2. Builds DeskAgent and DeskAgent-Setup-<version>.exe (scripts\build_release.ps1).
      3. Makes deskagent-source-<version>.zip from Git (no .env, no .venv, no history) and SHA256SUMS.txt.
      4. Creates the GitHub release with those files (needs the GitHub CLI: winget install GitHub.cli,
         then gh auth login once).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\publish_release.ps1
#>
[CmdletBinding()]
param([switch]$RunTests)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
function Fail($m) { Write-Host "`nNOT PUBLISHED: $m" -ForegroundColor Red; exit 1 }

if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { Fail "Install the GitHub CLI first: winget install GitHub.cli, then run: gh auth login" }
if (git status --porcelain) { Fail "There are changes that are not committed. Commit them first (git add . ; git commit -m ...)." }
git push
if ($LASTEXITCODE -ne 0) { Fail "git push failed (see above)." }

$py = Join-Path $Root ".venv\Scripts\python.exe"
$version = (& $py -c "import deskagent; print(deskagent.__version__)").Trim()
$tag = "v$version"
gh release view $tag *> $null
if ($LASTEXITCODE -eq 0) { Fail "Release $tag already exists. Raise the version in deskagent\__init__.py and packaging\deskagent.iss first." }

$buildArgs = @()
if (-not $RunTests) { $buildArgs += "-SkipTests" }
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\build_release.ps1") @buildArgs
if ($LASTEXITCODE -ne 0) { Fail "The build failed (see above)." }

$dist = Join-Path $Root "dist"
git archive --format=zip --prefix="deskagent-source-$version/" -o (Join-Path $dist "deskagent-source-$version.zip") HEAD
$files = @("DeskAgent-Setup-$version.exe", "deskagent-source-$version.zip", "DeskAgent-$version-portable.zip") | ForEach-Object { Join-Path $dist $_ }
$lines = foreach ($f in $files) {
    if (-not (Test-Path $f)) { Fail "$f was not built." }
    "{0}  {1}" -f (Get-FileHash $f -Algorithm SHA256).Hash.ToLower(), (Split-Path $f -Leaf)
}
$sums = Join-Path $dist "SHA256SUMS.txt"
$lines | Out-File -FilePath $sums -Encoding ascii

$notes = Join-Path $Root ("docs\RELEASE_" + ($version -replace '\.', '_') + ".md")
$noteArgs = @("--generate-notes")
if (Test-Path $notes) { $noteArgs = @("--notes-file", $notes) }
gh release create $tag @files $sums --title "DeskAgent $version" --target (git rev-parse HEAD) @noteArgs
if ($LASTEXITCODE -ne 0) { Fail "gh release create failed (see above)." }
Write-Host "`nPublished DeskAgent $version. Every PC with DeskAgent installs it within a few hours (or send /update now)." -ForegroundColor Green
