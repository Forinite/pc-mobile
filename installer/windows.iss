; Windows installer (Inno Setup). Per user: no administrator rights needed.
;   iscc /DAppName="PC Pilot" /DExe=PCPilot /DVersion=1.4 /DBuild=12 /DAppId=pcpilot installer\windows.iss
[Setup]
AppId={#AppId}-forinite
AppName={#AppName}
AppVersion={#Version}.{#Build}
AppPublisher=Forinite
DefaultDirName={localappdata}\Programs\{#Exe}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\out
OutputBaseFilename={#Exe}-Setup-{#Version}-windows
SetupIconFile=..\pc\icon.ico
UninstallDisplayIcon={app}\{#Exe}.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
ChangesEnvironment=yes
ArchitecturesAllowed=x64compatible

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"
#if Exe == "PCPilot"
Name: clipath; Description: "Add the command ""pilot"" to the terminal (PATH)"
#endif

[Files]
Source: "..\pc\dist\{#Exe}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "..\pc\dist\PCMCP.exe"; DestDir: "{app}"; Flags: ignoreversion
#if Exe == "PCPilot"
Source: "..\pc\dist\pilot.exe"; DestDir: "{app}\cli"; Flags: ignoreversion
#endif

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#Exe}.exe"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#Exe}.exe"; Tasks: desktopicon

[Registry]
; the app itself writes this value (start with Windows); it only has to go away with the app
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "{#Exe}"; Flags: uninsdeletevalue
#if Exe == "PCPilot"
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}\cli"; Tasks: clipath; Check: NotOnPath
#endif

[Run]
Filename: "{app}\{#Exe}.exe"; Description: "Start {#AppName}"; Flags: nowait postinstall skipifsilent

#if Exe == "PCPilot"
[Code]
function NotOnPath: Boolean;
var P: String;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', P) then P := '';
  Result := Pos(';' + Lowercase(ExpandConstant('{app}\cli')) + ';', ';' + Lowercase(P) + ';') = 0;
end;

{ Takes only our own folder out of the user's PATH again. }
procedure CurUninstallStepChanged(Step: TUninstallStep);
var P, Dir: String; I: Integer;
begin
  if (Step <> usPostUninstall) or not RegQueryStringValue(HKCU, 'Environment', 'Path', P) then Exit;
  Dir := ';' + ExpandConstant('{app}\cli');
  I := Pos(Lowercase(Dir) + ';', Lowercase(P) + ';');
  if I > 0 then begin
    Delete(P, I, Length(Dir));
    RegWriteExpandStringValue(HKCU, 'Environment', 'Path', P);
  end;
end;
#endif
