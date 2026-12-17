; Pagurus Cloud fuer Windows – Installer (Inno Setup 6)
; Erst build.py laufen lassen, dann:  iscc /DVersion=1.37.0 pagurus-cloud.iss
; Installiert ohne Adminrechte nach %LOCALAPPDATA%\Programs\Pagurus Cloud. Der Ordner "daten" bleibt bei
; Update und Deinstallation erhalten.

#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{6E0B1C55-7A2F-4F5C-9E43-50A6C1D2B7A1}
AppName=Pagurus Cloud
AppVersion={#Version}
AppVerName=Pagurus Cloud {#Version} (Beta)
AppPublisher=Pagurus OS
AppPublisherURL=https://github.com/riffos-dev/pagurus
DefaultDirName={localappdata}\Programs\Pagurus Cloud
DefaultGroupName=Pagurus Cloud
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=pagurus-cloud-setup-{#Version}
SetupIconFile=dist\paket\pagurus.ico
UninstallDisplayIcon={app}\pagurus.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=dist\paket\LICENSE.txt
CloseApplications=yes

[Languages]
Name: "de"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "Symbol auf dem Desktop"; GroupDescription: "Zusätzlich:"

[Files]
Source: "dist\paket\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; alte Programmdateien entfernen (daten\ bleibt)
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"

[Icons]
Name: "{group}\Pagurus Cloud"; Filename: "{app}\Pagurus Cloud starten.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\pagurus.ico"
Name: "{group}\Pagurus Cloud – Einstellungen"; Filename: "{app}\Einstellungen.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\pagurus.ico"
Name: "{group}\Pagurus Cloud im Browser"; Filename: "http://localhost:8080"; IconFilename: "{app}\pagurus.ico"
Name: "{group}\Ordner mit Daten"; Filename: "{app}\daten"
Name: "{group}\Liesmich"; Filename: "{app}\LIESMICH.txt"
Name: "{group}\Pagurus Cloud deinstallieren"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Pagurus Cloud"; Filename: "{app}\Pagurus Cloud starten.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\pagurus.ico"; Tasks: desktopicon

[Dirs]
Name: "{app}\daten"; Flags: uninsneveruninstall

[Run]
Filename: "{app}\Pagurus Cloud starten.cmd"; WorkingDir: "{app}"; Description: "Pagurus Cloud jetzt starten"; Flags: postinstall nowait shellexec skipifsilent

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Get-Process python,mosquitto -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -like '{app}\*' } | Stop-Process -Force"""; Flags: runhidden; RunOnceId: "StopCloud"

[Code]
// Laufende Cloud aus diesem Ordner vor einem Update beenden (sonst sind python.exe/mosquitto.exe gesperrt)
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  rc: Integer;
begin
  Exec('powershell.exe', '-NoProfile -ExecutionPolicy Bypass -Command "Get-Process python,mosquitto -ErrorAction SilentlyContinue | Where-Object { $_.Path -like ''' + ExpandConstant('{app}') + '\*'' } | Stop-Process -Force"', '', SW_HIDE, ewWaitUntilTerminated, rc);
  Result := '';
end;

// Plugins: Auswahl nur bei der Erstinstallation (gibt es daten\einstellungen.txt schon, bleibt alles, wie es ist).
// Der erste Start (start.py) übernimmt daten\plugins-auswahl.txt in einstellungen.txt. Unter Windows gibt es nur
// die Plugins ohne eigene Dienste; die Liste entspricht PLUGIN_FLAGS in start.py.
var
  PluginPage: TInputOptionWizardPage;

const
  PluginCount = 7;

function PluginFlag(i: Integer): String;
begin
  case i of
    0: Result := 'WIZ';
    1: Result := 'DENON';
    2: Result := 'FRITZ';
    3: Result := 'VICTRON';
    4: Result := 'ANWESENHEIT';
    5: Result := 'HISTORY';
  else
    Result := 'MESHCORE';
  end;
end;

procedure InitializeWizard;
begin
  PluginPage := CreateInputOptionPage(wpSelectDir, 'Plugins',
    'Welche Plugins sollen gleich mit installiert werden?',
    'Die Grundversion enthält Geräte, Räume, Automatik, Energie, Firmware und Sicherungen. ' +
    'Plugins lassen sich später jederzeit unter Einstellungen → Plugins installieren und löschen.', False, False);
  PluginPage.Add('WiZ-Lampen und -Steckdosen');
  PluginPage.Add('Denon-/Marantz-Receiver');
  PluginPage.Add('FRITZ!DECT über die FRITZ!Box');
  PluginPage.Add('Victron per Bluetooth');
  PluginPage.Add('Anwesenheit (wer ist zuhause)');
  PluginPage.Add('Verlauf (Messwerte langfristig, Diagramme)');
  PluginPage.Add('MeshCore-Proxy (Zustände und Befehle übers Funknetz)');
  PluginPage.Values[5] := True;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PluginPage <> nil) and (PageID = PluginPage.ID) and
            FileExists(ExpandConstant('{app}\daten\einstellungen.txt'));
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  i: Integer;
  S: String;
begin
  if (CurStep = ssPostInstall) and not FileExists(ExpandConstant('{app}\daten\einstellungen.txt')) then
  begin
    S := '# Plugin-Auswahl aus dem Setup (der erste Start uebernimmt sie nach einstellungen.txt)' + #13#10;
    for i := 0 to PluginCount - 1 do
      if PluginPage.Values[i] then
        S := S + PluginFlag(i) + '=1' + #13#10
      else
        S := S + PluginFlag(i) + '=0' + #13#10;
    SaveStringToFile(ExpandConstant('{app}\daten\plugins-auswahl.txt'), S, False);
  end;
end;
