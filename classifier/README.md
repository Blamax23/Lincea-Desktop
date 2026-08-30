# Classificateur Rallye

App pour trier des vidéos de rallye par numéro de voiture (YOLO + OCR) avec une interface Streamlit.

## Ce qui est inclus

- Moteur fiabilisé dans `engine.py` :
  - **Vote multi-frames** (consensus) au lieu d'une seule lecture
  - **Filtre de netteté** (Laplacien) pour écarter les frames floues
  - **Stabilité** : les numéros peu sûrs vont dans `_A_VERIFIER/` au lieu d'un mauvais dossier
  - **Normalisation** des numéros avec suffixe lettre (`0B` n'est plus lu `08`)
  - **Multi-passages** : plusieurs voitures détectées dans une même vidéo longue (caméra fixe)
  - **Sortie vidéo** : 1 passage → vidéo entière ; plusieurs → un clip `[début−5s ; fin+5s]` par passage
  - **Liste des engagés** optionnelle (bonus ou mode strict)
- Monteur automatique dans `montage.py` : un montage par numéro
- **UI desktop (CustomTkinter)** dans `app_ctk.py` : fenêtre native au thème sombre moderne, config à gauche, progression/logs à droite, tous les paramètres réglables
- Progression et logs via callbacks d'evenements
- (`app.py`, l'ancienne UI Streamlit, est dépréciée)

### macOS : module Tk requis

CustomTkinter a besoin de Tk, non fourni par défaut avec le Python de Homebrew :

```bash
brew install python-tk@3.11
```

Le lanceur `lancer_mac.command` le détecte et l'installe au besoin. Sur Windows, Tk est inclus avec Python.

## Dépendance système : ffmpeg

La découpe de clips et le montage utilisent **ffmpeg**, qui n'est pas un paquet pip.

- macOS : `brew install ffmpeg`
- Windows : télécharger sur https://www.gyan.dev/ffmpeg/builds/ et ajouter au PATH

Sans ffmpeg, le tri fonctionne quand même : les vidéos multi-passages sont copiées entières (pas de clips) et le montage est désactivé.

## Installation

Depuis le dossier `classifier`:

```bash
cd classifier
python3 -m venv .venv
source .venv/bin/activate
pip install -r src/requirements.txt
```

Si tu vois l'erreur `No module named 'paddle'`, reinstalle les dependances de ce dossier:

```bash
pip install -r requirements.txt
```

## Lancement

```bash
python src/app_ctk.py
```

(Les lanceurs `lancer_mac.command` / `lancer_windows.bat` font ça automatiquement, venv + dépendances incluses.)

## Lanceurs prets a l'emploi

- Windows: `lancer_windows.bat`
- macOS: `lancer_mac.command`

Ces scripts font automatiquement:

1. Creation de `.venv` si absent
2. Installation des dependances
3. Lancement de Streamlit

Pour partager a un ami:

1. Envoie le dossier `classifier` en zip
2. Sur Windows: double-clic sur `lancer_windows.bat`
3. Sur macOS: double-clic sur `lancer_mac.command`

## Paramètres réglables dans l'interface

Tous regroupés dans des volets dépliables (valeurs par défaut entre parenthèses) :

**Paramètres de détection**
- Pas de frames (3) : 1 frame analysée sur N
- Confiance YOLO mini (0.20)
- Netteté mini (15) : seuil en dessous duquel un crop est jugé flou
- Frames distinctes mini (2) : sinon le numéro va dans `_A_VERIFIER/`
- Multi-passages (activé) + écart entre passages (2 s)

**Sortie vidéo**
- Ranger les vidéos (activé)
- Marge des clips (5 s)
- Déplacer au lieu de copier (désactivé) — attention : retire l'original

**Liste des engagés** : upload d'un CSV/txt (1 numéro par ligne) + mode strict optionnel

**Montage automatique** : générer un montage par numéro après le tri (+ option ré-encodage)

Le modèle YOLO se choisit dans la liste (fichiers `.pt` de `src/models`).

## Dossiers de sortie produits

- `<numéro>/` : crop, frame pleine, et vidéo/clip(s) du numéro
- `_A_VERIFIER/<numéro>/` : numéros détectés mais peu fiables (à valider)
- `_SANS_RESULTAT/` : vidéos sans numéro lisible
- `_MONTAGES/<numéro>.mp4` : montages (si activé)

## Modeles YOLO

Depose tes modeles `.pt` dans `src/models`.
L'application affiche automatiquement la liste de ces modeles.

## EXE Windows (sans Python chez l'ami)

Objectif: ton ami double-clique seulement sur `RallyeClassifier.exe`.

1. Sur un PC Windows, ouvre le dossier `classifier`
2. Lance `build_windows_exe.bat`
3. Le build genere:
	- `dist/RallyeClassifier/` (dossier runnable)
	- `dist/RallyeClassifier_windows.zip` (a envoyer)

Ton ami n'a rien a installer: il dezippe et lance l'exe.
