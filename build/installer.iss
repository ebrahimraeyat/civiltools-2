; civilTools installer — wraps the launcher runtime from build_runtime.py.
;
; Build order:
;   conda activate civiltools
;   python build/build_runtime.py
;   python build/build_installer.py        (or run ISCC on this file)
;
; The installed folder is the fixed runtime only. The updatable packages
; (civiltools, etabs_api) are seeded into %LOCALAPPDATA%\civilTools\civilTools\pkgs
; on first launch and replaced there by the in-app updater.
;
; Output: dist/installer/civilTools-<version>-Setup.exe

#define AppName        "civilTools"
#define AppVersion     "1.0.0"
#define AppPublisher   "civilTools"
#define AppExeName     "civiltools.exe"
#define SourceDir      "..\dist\runtime\civiltools"

[Setup]
AppId={{8E2C4B71-9D3A-4F6E-9C1B-7A5D0E3F2B14}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
; Per-user install in %LOCALAPPDATA%\Programs\civilTools — no admin rights
; and the updatable packages live in the user's AppData as well.
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist\installer
OutputBaseFilename=civilTools-{#AppVersion}-Setup
SetupIconFile=..\resources\icons\civiltools.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; A running instance holds the exe open; ask the user to close it first.
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; \
    GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; The fixed runtime: _internal\ (PySide6, OCC, numpy, ...) and seed_pkgs\
; with the initial civiltools and etabs_api packages copied on first launch.
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#AppName}}"; \
    Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Nothing outside {app} is touched: user settings and licence data stay in
; %APPDATA% on purpose, so an uninstall does not wipe a licence key.
Type: filesandordirs; Name: "{app}\_internal"
