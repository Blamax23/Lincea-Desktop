; Script Inno Setup — transforme le dossier PyInstaller (dist\RallyeClassifier)
; en un vrai installateur Windows (RallyeClassifierSetup.exe) : double-clic,
; Suivant/Suivant/Installer, raccourcis Bureau + Menu Démarrer, désinstalleur
; propre dans "Applications". Aucune installation de Python requise côté
; client : l'exe généré par PyInstaller embarque déjà tout l'interpréteur.
;
; Prérequis pour compiler CE script : Inno Setup (gratuit) — https://jrsoftware.org/isinfo.php
; Compilation : ISCC.exe installer.iss   (ou "Build" dans l'app Inno Setup)
; Attend que "dist\RallyeClassifier\" existe déjà (résultat de build_windows_exe.bat).
;
; StageDir : certains fichiers de licences de torch ont des chemins TRES
; profonds (torch-2.13.0.dist-info\licenses\third_party\...\LICENSE). Combine
; a un chemin de build deja long (ex: checkout GitHub Actions), ca depasse la
; limite Windows de 260 caracteres et ISCC plante avec "system cannot find the
; path specified". Par defaut on compile depuis "dist\RallyeClassifier"
; (chemin local, generalement court) ; en CI, on passe un chemin racine court
; via /DStageDir=C:\rc\RallyeClassifier pour rester sous la limite.
#ifndef StageDir
  #define StageDir "dist\RallyeClassifier"
#endif

; OutputName : permet de compiler la version "libre" (edition.py avec
; LICENSE_REQUIRED = False, voir build_windows_exe.bat free) sous un nom de
; fichier distinct de la version normale, pour ne pas ecraser l'un avec
; l'autre quand on build les deux localement. Meme AppId dans les deux cas :
; c'est le meme logiciel, une seule "case" dans Applications par machine.
#ifndef OutputName
  #define OutputName "RallyeClassifierSetup"
#endif

; MyAppVersion : fournie par la CI (tag vX.Y.Z -> "X.Y.Z", build de test ->
; "build-<n>"), via /DMyAppVersion=... ; "dev" pour un build local.
#ifndef MyAppVersion
  #define MyAppVersion "dev"
#endif

#define MyAppName "RallyeClassifier"
#define MyAppExeName "RallyeClassifier.exe"
#define MyAppPublisher "Adrille Rallye"

[Setup]
AppId={{5B1A8C3E-7D2F-4E6A-9C1B-3F8A2D5E9B41}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=dist
OutputBaseFilename={#OutputName}
Compression=lzma2
SolidCompression=yes
; Admin necessaire pour installer dans Program Files ET pour ajouter
; l'exclusion Windows Defender automatiquement (voir section [Run]).
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[InstallDelete]
; Mise a jour par-dessus une version precedente : on vide l'ancien build avant
; de copier le nouveau, sinon les fichiers retires d'une version a l'autre (DLL,
; modules Python) restent et peuvent entrer en conflit. Les donnees de
; l'utilisateur sont ailleurs (~\.rallye_classifier), elles ne sont pas touchees.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
; Recopie tout le contenu du build PyInstaller (exe + dossier _internal + modeles).
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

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
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Add-MpPreference -ExclusionPath '{app}'"""; Flags: runhidden; StatusMsg: "Configuration de l'antivirus..."
Filename: "{app}\{#MyAppExeName}"; Description: "Lancer {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Remove-MpPreference -ExclusionPath '{app}'"""; Flags: runhidden; RunOnceId: "RemoveDefenderExclusion"
