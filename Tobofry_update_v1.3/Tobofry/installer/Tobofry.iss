; Tobofry installer (Inno Setup 6). Built automatically by the GitHub workflow.
; Created by Dr. Gurumurthy.
#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif
#define MyAppName "Tobofry"
#define MyAppPublisher "Dr. Gurumurthy"
#define MyAppExe "Tobofry.exe"

[Setup]
AppId={{7B1F3C2E-9A4D-4E8B-B6C1-2D5F8E0A9C31}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL=https://github.com/guru385/Tobofry
AppCopyright=(c) 2026 Dr. Gurumurthy
; per-user install: no admin rights needed, and Tobofry can update itself
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\Tobofry
DefaultGroupName=Tobofry
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
SetupIconFile=..\assets\tobofry.ico
UninstallDisplayIcon={app}\{#MyAppExe}
OutputDir=..\dist
OutputBaseFilename=Tobofry-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "openwith"; Description: "Add 'Open with Tobofry' for Word and PDF files"; GroupDescription: "Explorer:"

[Files]
Source: "..\dist\{#MyAppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Tobofry"; Filename: "{app}\{#MyAppExe}"; Comment: "Tobofry - created by Dr. Gurumurthy"
Name: "{group}\Uninstall Tobofry"; Filename: "{uninstallexe}"
Name: "{userdesktop}\Tobofry"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon; Comment: "Tobofry - created by Dr. Gurumurthy"

[Registry]
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.docx\shell\Tobofry"; ValueType: string; ValueName: ""; ValueData: "Open with Tobofry"; Tasks: openwith; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.docx\shell\Tobofry"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#MyAppExe}"; Tasks: openwith
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.docx\shell\Tobofry\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExe}"" ""%1"""; Tasks: openwith
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\Tobofry"; ValueType: string; ValueName: ""; ValueData: "Open with Tobofry"; Tasks: openwith; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\Tobofry"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#MyAppExe}"; Tasks: openwith
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.pdf\shell\Tobofry\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExe}"" ""%1"""; Tasks: openwith

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "Start Tobofry now"; Flags: nowait postinstall skipifsilent
