; Script Inno Setup de Lincea Desktop : transforme le dossier PyInstaller
; (dist\Lincea) en un vrai installateur Windows (LinceaSetup.exe) : double-clic,
; Suivant/Suivant/Installer, raccourcis Bureau + Menu Demarrer, desinstalleur
; propre dans « Applications ». Aucune installation de Python cote client.
;
; Meme principe que classifier\installer.iss (RallyeClassifier), plus :
; - Microsoft Edge WebView2, le moteur d'affichage de la fenetre (pywebview) :
;   deja present sur Windows 11 et la plupart des Windows 10 a jour ; sinon,
;   son petit installateur officiel (~2 Mo, telecharge le reste) est lance.
;
; Prerequis : Inno Setup 6 (gratuit) — https://jrsoftware.org/isinfo.php
; Compilation : ISCC.exe installer.iss   (apres build_windows.bat)
;
; StageDir : chemin COURT du build en CI (limite Windows de 260 caracteres,
; depassee par les licences tres profondes de torch) : /DStageDir=C:\lc\Lincea
#ifndef StageDir
  #define StageDir "dist\Lincea"
#endif

; OutputName : nom distinct pour l'edition libre (sans connexion).
#ifndef OutputName
  #define OutputName "LinceaSetup"
#endif

; MyAppVersion : fournie par la CI (tag desktop-vX.Y.Z -> "X.Y.Z") ; "dev" en local.
#ifndef MyAppVersion
  #define MyAppVersion "dev"
#endif

; Installateur « bootstrapper » de WebView2, telecharge dans bin\ par la CI ou
; par build_windows.bat (https://go.microsoft.com/fwlink/p/?LinkId=2124703).
#ifndef WebView2Setup
  #define WebView2Setup "bin\MicrosoftEdgeWebview2Setup.exe"
#endif

#define MyAppName "Lincea"
#define MyAppExeName "Lincea.exe"
#define MyAppPublisher "Lincea"
#define MyAppURL "https://lincea.app"

[Setup]
; Nouveau logiciel : AppId distinct de RallyeClassifier (les deux peuvent cohabiter).
AppId={{A3E6F1C2-58B4-4D7A-9E21-6C0F4B8D2E57}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=dist
OutputBaseFilename={#OutputName}
SetupIconFile=assets\lincea.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2
SolidCompression=yes
; Admin : installation dans Program Files, exclusion Windows Defender, WebView2.
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[InstallDelete]
; Mise a jour : on vide l'ancien build avant de copier le nouveau (fichiers
; retires d'une version a l'autre). Les donnees de l'utilisateur sont dans
; ~\.rallye_classifier : elles ne sont pas touchees.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#WebView2Setup}"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: not WebView2Installed

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Désinstaller {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"

[Run]
; WebView2 absent : installation silencieuse (necessite internet).
Filename: "{tmp}\MicrosoftEdgeWebview2Setup.exe"; Parameters: "/silent /install"; StatusMsg: "Installation de Microsoft Edge WebView2..."; Flags: waituntilterminated; Check: not WebView2Installed
; Exclusion Windows Defender : evite le faux positif « Failed to load Python
; DLL » vu en production avec RallyeClassifier (fichier interne mis en
; quarantaine). Sans effet bloquant si Defender est absent ou refuse.
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Add-MpPreference -ExclusionPath '{app}'"""; Flags: runhidden; StatusMsg: "Configuration de l'antivirus..."
Filename: "{app}\{#MyAppExeName}"; Description: "Lancer {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Remove-MpPreference -ExclusionPath '{app}'"""; Flags: runhidden; RunOnceId: "RemoveDefenderExclusion"

[Code]
const
  WebView2Key = '\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function HasVersion(Root: Integer; SubKey: String): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(Root, SubKey, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0');
end;

{ Cles documentees par Microsoft pour detecter le runtime WebView2 (installe
  pour la machine ou pour l'utilisateur). }
function WebView2Installed(): Boolean;
begin
  Result := HasVersion(HKLM, 'SOFTWARE\WOW6432Node' + WebView2Key)
         or HasVersion(HKLM, 'SOFTWARE' + WebView2Key)
         or HasVersion(HKCU, 'Software' + WebView2Key);
end;
