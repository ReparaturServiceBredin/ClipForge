; Inno-Setup-Skript fuer ClipForge (Inno Setup 6)
; Wird von build.bat aufgerufen:  ISCC /DMyAppVersion=1.0.0 packaging\installer.iss
; Erwartet den onedir-Build in dist\ClipForge (inkl. ffmpeg\).

#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif
#define MyAppName "ClipForge"
#define MyAppExe "ClipForge.exe"
#define MyAppPublisher "ClipForge"

[Setup]
AppId={{8F3C2B71-5A4E-4C2B-9E61-2C7D4F1A9B30}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\installer_output
OutputBaseFilename=ClipForge-Setup-{#MyAppVersion}
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#MyAppExe}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Standard: Installation ohne Adminrechte (pro Benutzer); im Dialog auf "fuer alle" umschaltbar
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
MinVersion=10.0.17763
CloseApplications=yes

[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
german.CliShortcut=ClipForge Kommandozeile
english.CliShortcut=ClipForge command line
german.OllamaMissing=Ollama ist nicht installiert.%n%nClipForge nutzt Ollama fuer die lokale KI-Analyse der Highlights. Ohne Ollama funktioniert die App mit einer einfacheren Heuristik oder einem eigenen API-Key.%n%nJetzt die Ollama-Downloadseite oeffnen?
english.OllamaMissing=Ollama is not installed.%n%nClipForge uses Ollama for local AI highlight detection. Without Ollama the app falls back to a simpler heuristic or your own API key.%n%nOpen the Ollama download page now?

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\ClipForge\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; WorkingDir: "{app}"
Name: "{group}\{cm:CliShortcut}"; Filename: "{cmd}"; Parameters: "/k clipforge-cli.exe --help"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExe}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
; Nach einem Auto-Update (stille Installation) ClipForge automatisch wieder starten
Filename: "{app}\{#MyAppExe}"; Flags: nowait; Check: WizardSilent

[UninstallDelete]
; Projekte, Modelle und Einstellungen in %APPDATA%\ClipForge bleiben bewusst erhalten.
Type: filesandordirs; Name: "{app}\_internal\__pycache__"

[Code]
function OllamaInstalled(): Boolean;
begin
  Result := FileExists(ExpandConstant('{localappdata}\Programs\Ollama\ollama.exe')) or
            FileExists(ExpandConstant('{commonpf}\Ollama\ollama.exe'));
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ErrCode: Integer;
begin
  if (CurStep = ssPostInstall) and (not WizardSilent()) and (not OllamaInstalled()) then
  begin
    if MsgBox(ExpandConstant('{cm:OllamaMissing}'), mbInformation, MB_YESNO) = IDYES then
      ShellExec('open', 'https://ollama.com/download', '', '', SW_SHOWNORMAL, ewNoWait, ErrCode);
  end;
end;
