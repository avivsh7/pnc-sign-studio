; Inno Setup script for PNC-1100 Sign Studio
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{2F217861-6095-4B8F-A376-4043ACF65BD4}
AppName=PNC-1100 Sign Studio
AppVersion={#AppVersion}
AppPublisher=PNC-1100 Sign Studio
DefaultDirName={autopf}\PNC-1100 Sign Studio
DefaultGroupName=PNC-1100 Sign Studio
OutputDir=..\dist
OutputBaseFilename=PNC1100SignStudio-Setup
SetupIconFile=app.ico
UninstallDisplayIcon={app}\PNC1100SignStudio.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=yes

[Languages]
Name: "hebrew"; MessagesFile: "compiler:Languages\Hebrew.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\PNC1100SignStudio.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\PNC-1100 Sign Studio"; Filename: "{app}\PNC1100SignStudio.exe"
Name: "{group}\{cm:UninstallProgram,PNC-1100 Sign Studio}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\PNC-1100 Sign Studio"; Filename: "{app}\PNC1100SignStudio.exe"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Classes\.pnc"; ValueType: string; ValueName: ""; ValueData: "PNC1100SignStudio.Project"; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\PNC1100SignStudio.Project"; ValueType: string; ValueName: ""; ValueData: "PNC-1100 Sign Studio Project"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\PNC1100SignStudio.Project\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\PNC1100SignStudio.exe,0"
Root: HKA; Subkey: "Software\Classes\PNC1100SignStudio.Project\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\PNC1100SignStudio.exe"" ""%1"""

[Run]
Filename: "{app}\PNC1100SignStudio.exe"; Description: "{cm:LaunchProgram,PNC-1100 Sign Studio}"; Flags: nowait postinstall skipifsilent
