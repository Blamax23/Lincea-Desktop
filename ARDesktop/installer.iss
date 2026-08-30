; Script Inno Setup — transforme le dossier PyInstaller (dist\RallyeClassifier)
; en un vrai installateur Windows (RallyeClassifierSetup.exe) : double-clic,
; Suivant/Suivant/Installer, raccourcis Bureau + Menu Démarrer, désinstalleur
; propre dans "Applications". Aucune installation de Python requise côté
; client : l'exe généré par PyInstaller embarque déjà tout l'interpréteur.
;
; Prérequis pour compiler CE script : Inno Setup (gratuit) — https://jrsoftware.org/isinfo.php
; Compilation : ISCC.exe installer.iss   (ou "Build" dans l'app Inno Setup)
; Attend que "dist\RallyeClassifier\" existe déjà (résultat de build_windows_exe.bat).

#define MyAppName "RallyeClassifier"
#define MyAppVersion "1.0"
#define MyAppExeName "RallyeClassifier.exe"
#define MyAppPublisher "Adrille Rallye"

[Setup]
AppId={{5B1A8C3E-7D2F-4E6A-9C1B-3F8A2D5E9B42}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=dist
OutputBaseFilename=RallyeClassifierSetup
Compression=lzma2
SolidCompression=yes
; Admin necessaire pour installer dans Program Files ET pour ajouter
; l'exclusion Windows Defender automatiquement (voir section [Run]).
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Files]
; Recopie tout le contenu du build PyInstaller (exe + dossier _internal + modeles).
Source: "dist\RallyeClassifier\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Desinstaller {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"

[Run]
; Ajoute automatiquement le dossier d'installation aux exclusions Windows
; Defender -> evite le faux-positif "Failed to load Python DLL" observe en
; production (Defender qui met en quarantaine un fichier interne au build).
; "ContinueOnError" : si Defender est desactive/absent ou la commande echoue,
; on n'empeche pas le reste de l'installation.
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Add-MpPreference -ExclusionPath '{app}'"""; Flags: runhidden; StatusMsg: "Configuration de l'antivirus..."; ContinueOnError: yes
Filename: "{app}\{#MyAppExeName}"; Description: "Lancer {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Remove-MpPreference -ExclusionPath '{app}'"""; Flags: runhidden; RunOnceId: "RemoveDefenderExclusion"
