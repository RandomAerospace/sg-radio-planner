; Inno Setup 6.7. Run by packaging/build.ps1, which fills build\app first.
#ifndef Version
  #define Version "1.1.0"
#endif
#define App "SG Radio Planner"

[Setup]
AppId={{7C0B6B0E-5E0B-4B53-9B0A-9D1C2F4E8A31}
AppName={#App}
AppVersion={#Version}
AppPublisher=RandomAerospace
AppPublisherURL=https://github.com/RandomAerospace/sg-radio-planner
DefaultDirName={localappdata}\Programs\{#App}
DisableProgramGroupPage=yes
; per user: the app writes its caches and saved stations beside itself
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; the mutex desktop.pyw holds while its window is open
AppMutex=SGRadioPlanner8317
SetupIconFile=..\app\planner.ico
UninstallDisplayIcon={app}\app\planner.ico
LicenseFile=..\LICENSE
InfoBeforeFile=..\NOTICE.txt
OutputDir=..\dist
OutputBaseFilename=SG-Radio-Planner-Setup-{#Version}
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=4
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; an update must not leave old modules, tiles or edge lists behind; data\desktop (saved stations) stays
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\documentation"
Type: filesandordirs; Name: "{app}\data\rt"

[Files]
Source: "..\build\app\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#App}\{#App}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\desktop.pyw"""; WorkingDir: "{app}"; IconFilename: "{app}\app\planner.ico"; AppUserModelID: "SGRadioPlanner"
Name: "{autoprograms}\{#App}\Documentation"; Filename: "{app}\documentation\index.html"
Name: "{autodesktop}\{#App}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\desktop.pyw"""; WorkingDir: "{app}"; IconFilename: "{app}\app\planner.ico"; AppUserModelID: "SGRadioPlanner"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\desktop.pyw"""; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,{#App}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\data\rt"
Type: filesandordirs; Name: "{app}\data\cache"
Type: filesandordirs; Name: "{app}\data\channel"
Type: files; Name: "{app}\data\desktop-server.log"
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}\python"

[Code]
function HasWebView2: Boolean;
var V: String; K: String;
begin
  K := 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  Result := (RegQueryStringValue(HKLM32, 'SOFTWARE\' + K, 'pv', V) or RegQueryStringValue(HKCU, 'Software\' + K, 'pv', V)) and (V <> '') and (V <> '0.0.0.0');
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and not HasWebView2 then
    SuppressibleMsgBox('The app window needs the Microsoft Edge WebView2 Runtime, which was not found on this PC.' + #13#10#13#10 +
      'Get the Evergreen Bootstrapper from https://developer.microsoft.com/microsoft-edge/webview2/ and install it before starting SG Radio Planner.', mbInformation, MB_OK, IDOK);
end;
