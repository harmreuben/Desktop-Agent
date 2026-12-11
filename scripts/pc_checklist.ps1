<#
    The PC checklist: everything that can only be checked on your own Windows PC, in one go.
    1. Health check  2. All automated tests  3. Real mouse and keyboard tests  4. Cursor accuracy on every monitor
    It writes one report file to your Desktop: send that file to Claude.
    Keep hands off the mouse and keyboard while steps 3 and 4 run (about 2 minutes).
#>
param([string]$Project = "C:\Projects\ai-desktop-agent")
$ErrorActionPreference = "Continue"
Set-Location $Project
$py = Join-Path $Project ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Write-Host "Run scripts\setup.ps1 first." -ForegroundColor Red; Read-Host "Press Enter to close"; exit 1 }
$report = Join-Path ([Environment]::GetFolderPath("Desktop")) ("DeskAgent-checklist-" + (Get-Date -Format "yyyyMMdd-HHmm") + ".txt")
function Section($title) { "`n==================== $title ====================`n" | Tee-Object -FilePath $report -Append }
"DeskAgent PC checklist  $(Get-Date)" | Out-File $report -Encoding utf8
Section "1. Health check"
& $py -m deskagent doctor 2>&1 | Tee-Object -FilePath $report -Append
Section "2. Automated tests"
& $py -m pytest -q -p no:cacheprovider 2>&1 | Select-Object -Last 25 | Tee-Object -FilePath $report -Append
Write-Host "`nNext: the real mouse and keyboard. HANDS OFF for about 2 minutes." -ForegroundColor Yellow
Start-Sleep -Seconds 5
Section "3. Real mouse and keyboard tests"
& $py -m pytest -m desktop -v -p no:cacheprovider 2>&1 | Select-Object -Last 30 | Tee-Object -FilePath $report -Append
Section "4. Cursor accuracy"
& $py scripts\cursor_accuracy.py --yes 2>&1 | Tee-Object -FilePath $report -Append
Section "5. Screens"
Get-CimInstance -Namespace root\cimv2 -ClassName Win32_VideoController |
    Select-Object Name, CurrentHorizontalResolution, CurrentVerticalResolution | Format-Table | Out-String |
    Tee-Object -FilePath $report -Append
Write-Host "`nDone. Report saved to: $report" -ForegroundColor Green
Write-Host "Send that file to Claude." -ForegroundColor Green
Read-Host "Press Enter to close"
