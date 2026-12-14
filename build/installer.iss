; civilTools installer — wraps the portable folder from build_pyinstaller.py.
;
; Build order:
;   conda activate civiltools
;   python build/build_pyinstaller.py
;   python build/build_installer.py        (or run ISCC on this file)
;
; Output: dist/installer/civilTools-<version>-Setup.exe

#define AppName        "civilTools"
#define AppVersion     "1.0.0"
#define AppPublisher   "civilTools"
#define AppExeName     "civiltools.exe"
#define SourceDir      "..\dist\civiltools"

[Setup]
AppId={{8E2C4B71-9D3A-4F6E-9C1B-7A5D0E3F2B14}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; The app writes settings under %APPDATA%; no admin rights needed.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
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
; The whole portable folder, including _internal\ where PyInstaller puts the
; bundled .ui files, icons, help content and etabs_api.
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
