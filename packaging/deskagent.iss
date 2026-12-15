; Inno Setup script for DeskAgent. Built by scripts\build_release.ps1, which passes the version and folders.
; Per-user install (no admin rights needed), Start menu and optional desktop shortcut, optional start with
; Windows, and an uninstaller that keeps your data (tasks, settings, files) unless you delete it yourself.

#ifndef AppVersion
  #define AppVersion "20.1.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\DeskAgent"
#endif

[Setup]
AppId={{8B6C3F2E-5D41-4E7A-9C0B-2F3A1D6E7B90}
AppName=DeskAgent
AppVersion={#AppVersion}
AppVerName=DeskAgent {#AppVersion}
AppPublisher=Johnson
DefaultDirName={localappdata}\Programs\DeskAgent
DefaultGroupName=DeskAgent
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputBaseFilename=DeskAgent-Setup-{#AppVersion}
SetupIconFile=deskagent.ico
UninstallDisplayIcon={app}\DeskAgent.exe
UninstallDisplayName=DeskAgent
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start DeskAgent when I sign in to Windows"; GroupDescription: "Start-up:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; files from an older version are replaced cleanly
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\DeskAgent"; Filename: "{app}\DeskAgent.exe"; WorkingDir: "{app}"
Name: "{group}\DeskAgent health check"; Filename: "{cmd}"; Parameters: "/k ""{app}\deskagent-cli.exe"" doctor --browser"; WorkingDir: "{app}"
Name: "{group}\Uninstall DeskAgent"; Filename: "{uninstallexe}"
Name: "{autodesktop}\DeskAgent"; Filename: "{app}\DeskAgent.exe"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{userstartup}\DeskAgent"; Filename: "{app}\DeskAgent.exe"; WorkingDir: "{app}"; Tasks: startup

[Run]
Filename: "{app}\deskagent-cli.exe"; Parameters: "init"; Flags: runhidden waituntilterminated; StatusMsg: "Preparing DeskAgent's database..."
Filename: "{app}\DeskAgent.exe"; Description: "Open DeskAgent now"; Flags: nowait postinstall skipifsilent
; DeskAgent's own self-update runs this installer silently with /RELAUNCH: start the new version straight after
Filename: "{app}\DeskAgent.exe"; Flags: nowait; Check: Relaunching

[Code]
function Relaunching: Boolean;
begin
  Result := WizardSilent and (Pos('/RELAUNCH', UpperCase(GetCmdTail)) > 0);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    MsgBox('DeskAgent was removed.' + #13#10#13#10 +
           'Your tasks and settings are still in ' + ExpandConstant('{localappdata}') + '\DeskAgent, and your files in Documents\DeskAgent. ' +
           'Delete those folders yourself if you no longer need them.' + #13#10#13#10 +
           'Your keys and tokens stay in Windows Credential Manager (search for "DeskAgent" there to remove them).',
           mbInformation, MB_OK);
end;
