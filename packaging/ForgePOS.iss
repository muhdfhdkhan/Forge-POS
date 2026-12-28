; ForgePOS Windows installer (Inno Setup 6).
;
; Build the PyInstaller folder first:
;     python -m PyInstaller --noconfirm --clean packaging/forgepos.spec
; Then compile this script (packaging/build_installer.ps1 does both):
;     iscc /DAppVersion=1.0.0 packaging\ForgePOS.iss
;
; The app is installed per-user under %LOCALAPPDATA%\Programs\ForgePOS
; (PrivilegesRequired=lowest) so it needs no administrator rights and can write
; its hidden activation files (.forgepos-install, activation_config.json) into
; the program folder. Application data (database, backups, logs) stays in
; %LOCALAPPDATA%\ForgePOS and is kept when the program is uninstalled.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

#define AppName "ForgePOS"
#define AppPublisher "National Tech Forge"
#define AppExeName "ForgePOS.exe"
#define SourceDir "..\dist\ForgePOS"

[Setup]
AppId={{7C6E3D0B-4F6B-4F1A-9A54-2D8C5B7E9F31}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppCopyright=Copyright (C) 2026 National Tech Forge
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription=ForgePOS Setup
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\release
OutputBaseFilename=ForgePOS-Setup-{#AppVersion}
SetupIconFile=..\assets\icons\forgepos.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName} {#AppVersion}
LicenseFile=..\LICENSE
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Runtime activation files must never be bundled: each PC creates its own.
Source: "{#SourceDir}\*"; DestDir: "{app}"; Excludes: ".forgepos-install,activation_config.json,.forgepos.lic,.forgepos-otp.json"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Runtime activation files written into the program folder (if the folder is
; kept after uninstall because the user copied extra files into it, these are
; still removed). The database in %LOCALAPPDATA%\ForgePOS is never touched.
Type: files; Name: "{app}\.forgepos-install"
Type: files; Name: "{app}\activation_config.json"
