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
ArchitecturesAllowed=x64compatible

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"

[Files]
Source: "..\pc\dist\{#Exe}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "..\pc\dist\PCMCP.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#Exe}.exe"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#Exe}.exe"; Tasks: desktopicon

[Registry]
; the app itself writes this value (start with Windows); it only has to go away with the app
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "{#Exe}"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#Exe}.exe"; Description: "Start {#AppName}"; Flags: nowait postinstall skipifsilent
