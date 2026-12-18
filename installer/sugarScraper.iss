; Sugar Scraper Windows installer (Inno Setup 6.3+)
; Build with build-installer.ps1 / build-installer.bat

#define MyAppName "Sugar Scraper"
#define MyAppFolder "sugarScraper"
#define MyAppVersion "0.1.23"
#define MyAppPublisher "Sugar Scraper"
#define MyAppExeName "sugar-gui.exe"

[Setup]
AppId={{6B0F7E2A-4F1C-4D3B-9A6E-2C8D5B1E7F90}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppFolder}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=output
OutputBaseFilename=sugarScraper-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=assets\sugarScraper.ico
UninstallDisplayIcon={app}\sugarScraper.ico
UninstallDisplayName={#MyAppName}
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupLogging=yes
CloseApplications=yes
RestartApplications=no
UsePreviousAppDir=yes
VersionInfoVersion=0.1.23.0
VersionInfoProductName={#MyAppName}
VersionInfoDescription={#MyAppName} installer

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Dirs]
Name: "{app}\downloads"; Flags: uninsneveruninstall

[InstallDelete]
Type: files; Name: "{autoprograms}\sugarScraper.lnk"
Type: files; Name: "{autoprograms}\Uninstall sugarScraper.lnk"
Type: files; Name: "{autoprograms}\sugarScraper update diagnostics.lnk"
Type: files; Name: "{autodesktop}\sugarScraper.lnk"

[Files]
Source: "..\sugarscraper\*"; DestDir: "{app}\app\sugarscraper"; Flags: recursesubdirs createallsubdirs ignoreversion; Excludes: "__pycache__\*,*.pyc"
Source: "..\pyproject.toml"; DestDir: "{app}\app"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}\app"; Flags: ignoreversion
Source: "..\requirements.txt"; DestDir: "{app}\app"; Flags: ignoreversion
Source: "setup-env.ps1"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "..\tools\debug-update.ps1"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "..\tools\debug-update.bat"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "assets\sugarScraper.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\venv\Scripts\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\sugarScraper.ico"; Comment: "Browse and download Instagram reels"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\venv\Scripts\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\sugarScraper.ico"; Comment: "Browse and download Instagram reels"; Tasks: desktopicon
Name: "{autoprograms}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autoprograms}\{#MyAppName} update diagnostics"; Filename: "{app}\tools\debug-update.bat"; WorkingDir: "{app}"; IconFilename: "{app}\sugarScraper.ico"; Comment: "Collect update logs into a report"

[Run]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\tools\setup-env.ps1"" -AppDir ""{app}"" -AppVersion ""{#MyAppVersion}"""; StatusMsg: "Installing Python, packages and Firefox (internet required, this takes a few minutes)..."; Flags: runhidden waituntilterminated
Filename: "{app}\venv\Scripts\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent; Check: FileExists(ExpandConstant('{app}\setup-ok.txt'))

[UninstallDelete]
Type: filesandordirs; Name: "{app}\venv"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\cache"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\tools"
Type: files; Name: "{app}\setup.log"
Type: files; Name: "{app}\setup-ok.txt"
Type: files; Name: "{app}\runtime-version.txt"

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssDone then
  begin
    if not FileExists(ExpandConstant('{app}\setup-ok.txt')) then
      MsgBox('Setup could not finish installing Python and its packages.' + #13#10 +
             'Open the log below for the exact failing step.' + #13#10 + #13#10 +
             'Details: ' + ExpandConstant('{app}\setup.log'),
             mbError, MB_OK);
  end;
end;
