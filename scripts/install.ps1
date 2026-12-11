<#
.SYNOPSIS
    Installs DeskAgent on this PC: prerequisites, the app, shortcuts and (optionally) a backup.

.DESCRIPTION
    1. Installs Python 3.12 and Git with winget if they are missing (Node.js with -WithNode).
    2. Copies DeskAgent to the install folder (an existing install is updated; its .env and .venv are kept).
    3. Runs scripts\setup.ps1 (virtual environment, packages, database, health check).
    4. Restores a DeskAgent backup if one is given or found next to the installer.
    5. Adds DeskAgent shortcuts to the Desktop and the Start menu.

    Usually started by double-clicking "Install DeskAgent.cmd".

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
    powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1 -InstallDir D:\Apps\DeskAgent -WithNode
    powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1 -Backup "$env:USERPROFILE\Downloads\DeskAgent-backup.zip"
#>
[CmdletBinding()]
param(
    [string]$InstallDir = "C:\Projects\ai-desktop-agent",
    [string]$Backup = "",
    [switch]$WithNode,
    [switch]$RunTests,
    [switch]$NoShortcuts,
    [switch]$Yes
)

$ErrorActionPreference = "Stop"
$Source = Split-Path -Parent $PSScriptRoot

function Step($Message) { Write-Host "`n==> $Message" -ForegroundColor Cyan }
function Info($Message) { Write-Host "    $Message" }
function Fail($Message) {
    Write-Host "`nINSTALL FAILED: $Message" -ForegroundColor Red
    exit 1
}
function Has($Name) { return [bool](Get-Command $Name -ErrorAction SilentlyContinue) }
function Refresh-Path {
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machine;$user"
}
function Add-ToPath($Folder) {
    if ((Test-Path $Folder) -and -not (($env:Path -split ";") -contains $Folder)) {
        $env:Path = "$Folder;$env:Path"
    }
}
function Ask($Question) {
    if ($Yes) { return $true }
    $answer = Read-Host "$Question [Y/n]"
    return ($answer -eq "" -or $answer -match '^(y|yes)$')
}

function Find-Python {
    foreach ($candidate in "py|-3.12", "py|-3.11", "python|") {
        $parts = $candidate.Split("|")
        $exe = $parts[0]
        $pyArgs = @()
        if ($parts[1]) { $pyArgs = @($parts[1]) }
        if (-not (Has $exe)) { continue }
        try {
            $ver = & $exe @pyArgs -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        } catch { continue }
        if ($LASTEXITCODE -eq 0 -and "$ver" -match '^3\.(1[1-9])$') { return $ver }
    }
    return $null
}

function Winget-Install($Id, $Name, $Url, [string[]]$Extra = @()) {
    if (-not (Has "winget")) {
        Fail "$Name is not installed and winget (App Installer) is not available on this PC. Install $Name from $Url, then run this installer again."
    }
    Info "Installing $Name with winget. This can take a few minutes; Windows may ask for permission."
    $wingetArgs = @("install", "--id", $Id, "-e", "--source", "winget", "--accept-package-agreements",
                    "--accept-source-agreements", "--silent") + $Extra
    & winget @wingetArgs
    if ($LASTEXITCODE -ne 0) {
        Fail "winget could not install $Name (exit code $LASTEXITCODE). Install it from $Url, then run this installer again."
    }
    Refresh-Path
}

Write-Host "DeskAgent installer" -ForegroundColor Green
Write-Host "Install folder: $InstallDir"

# ---------- 1. Windows ----------
Step "Checking Windows"
$os = [Environment]::OSVersion.Version
if ($os.Major -lt 10) { Fail "DeskAgent needs Windows 10 or 11." }
Info "Windows $($os.Major).$($os.Minor) build $($os.Build), PowerShell $($PSVersionTable.PSVersion)"

# ---------- 2. Python ----------
Step "Python 3.12"
$ver = Find-Python
if ($ver) {
    Info "Found Python $ver"
} else {
    if (-not (Ask "Python 3.11+ was not found. Install Python 3.12 now?")) { Fail "Python is required." }
    Winget-Install "Python.Python.3.12" "Python 3.12" "https://www.python.org/downloads/windows/" @("--scope", "user")
    Add-ToPath (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312")
    Add-ToPath (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\Scripts")
    Add-ToPath (Join-Path $env:LOCALAPPDATA "Programs\Python\Launcher")
    $ver = Find-Python
    if (-not $ver) { Fail "Python was installed but cannot be found yet. Close this window, open a new one and run the installer again." }
    Info "Installed Python $ver"
}

# ---------- 3. Git ----------
Step "Git"
if (Has "git") {
    Info ((& git --version) -join " ")
} else {
    if (Ask "Git was not found (needed for coding checkpoints). Install Git now?") {
        Winget-Install "Git.Git" "Git" "https://git-scm.com/download/win"
        Add-ToPath "C:\Program Files\Git\cmd"
        if (Has "git") { Info ((& git --version) -join " ") } else { Info "Git installed; it will be found after a restart of DeskAgent." }
    } else {
        Info "Skipped. DeskAgent works, but coding checkpoints need Git."
    }
}

# ---------- 4. Node.js (optional) ----------
if ($WithNode) {
    Step "Node.js"
    if (Has "node") {
        Info "Node.js $((& node --version) -join ' ')"
    } else {
        Winget-Install "OpenJS.NodeJS.LTS" "Node.js LTS" "https://nodejs.org"
        Add-ToPath "C:\Program Files\nodejs"
    }
}

# ---------- 5. Copy the app ----------
Step "Copying DeskAgent"
$srcFull = (Resolve-Path $Source).Path.TrimEnd("\")
if (-not (Test-Path $InstallDir)) { New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null }
$dstFull = (Resolve-Path $InstallDir).Path.TrimEnd("\")
if ($srcFull -ieq $dstFull) {
    Info "Already in the install folder."
} else {
    if (Test-Path (Join-Path $dstFull "deskagent")) { Info "Updating the existing install (its .env and .venv are kept)." }
    & robocopy $srcFull $dstFull /E /XD ".venv" ".git" "__pycache__" ".pytest_cache" /XF ".env" "*.pyc" "DeskAgent-backup-*.zip" /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { Fail "Copying the files failed (robocopy exit code $LASTEXITCODE)." }
    Info "Copied to $dstFull"
}

# ---------- 6. Setup ----------
Step "Setting up (virtual environment, packages, database, health check)"
$setupArgs = @()
if (-not $RunTests) { $setupArgs += "-SkipTests" }
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dstFull "scripts\setup.ps1") @setupArgs
if ($LASTEXITCODE -ne 0) { Fail "Setup did not finish (see the messages above)." }
$python = Join-Path $dstFull ".venv\Scripts\python.exe"
$pythonw = Join-Path $dstFull ".venv\Scripts\pythonw.exe"

# ---------- 7. Backup ----------
if (-not $Backup) {
    $found = @(Get-ChildItem -Path $srcFull, (Split-Path -Parent $srcFull) -Filter "DeskAgent-backup-*.zip" -File -ErrorAction SilentlyContinue |
               Sort-Object LastWriteTime -Descending)
    if ($found.Count -gt 0 -and (Ask "Found backup $($found[0].Name). Restore it on this PC?")) {
        $Backup = $found[0].FullName
    }
}
if ($Backup) {
    Step "Restoring backup"
    if (-not (Test-Path $Backup)) { Fail "Backup file not found: $Backup" }
    & $python -m deskagent backup restore $Backup
    if ($LASTEXITCODE -ne 0) { Fail "The backup was not restored (see above). DeskAgent itself is installed." }
}

# ---------- 8. Shortcuts ----------
if (-not $NoShortcuts) {
    Step "Adding shortcuts"
    $shell = New-Object -ComObject WScript.Shell
    $places = @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))
    foreach ($folder in $places) {
        if (-not $folder) { continue }
        $link = $shell.CreateShortcut((Join-Path $folder "DeskAgent.lnk"))
        $link.TargetPath = $pythonw
        $link.Arguments = "-m deskagent app"
        $link.WorkingDirectory = $dstFull
        $link.Description = "DeskAgent - AI desktop agent"
        $link.Save()
        Info "Shortcut: $(Join-Path $folder 'DeskAgent.lnk')"
    }
}

Write-Host "`nDeskAgent is installed." -ForegroundColor Green
Write-Host "Next:"
Write-Host "  1. Open DeskAgent from the Desktop or Start menu."
Write-Host "  2. Add your AI provider key (keys are never copied between PCs)."
Write-Host "  3. Telegram: save a bot token on the Telegram page. Use a DIFFERENT bot than your other PC,"
Write-Host "     because one bot can only run on one PC at a time."
exit 0
