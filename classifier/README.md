# Classificateur Rallye

App desktop (CustomTkinter) pour trier des vidéos/photos de rallye par numéro
de voiture (YOLO + OCR).

## Ce qui est inclus

- Moteur fiabilisé dans `engine.py` :
  - **Vote multi-frames** (consensus pondéré) au lieu d'une seule lecture
  - **Filtre de netteté** (Laplacien) pour écarter les frames floues
  - **Stabilité** : les numéros peu sûrs vont dans `_A_VERIFIER/` au lieu d'un mauvais dossier
  - **Normalisation** des numéros avec suffixe lettre (`0B` n'est plus lu `08`,
    et un numéro normal + lettre comme `17B` est rejeté — convention rallye :
    la lettre n'existe que sur `0` pour les voitures ouvreuses)
  - **Multi-passages** : plusieurs voitures détectées dans une même vidéo longue (caméra fixe).
    Deux voitures qui se suivent sans trou de détection sont séparées si leurs numéros
    sont lus sur des plages de temps disjointes ; deux numéros différents ne fusionnent
    jamais (seule une lecture isolée sur 1 frame peut être absorbée par un passage fiable)
  - **Sortie vidéo** : 1 passage → vidéo entière (sauf vidéo longue : clip) ; plusieurs →
    un clip `[début−5s ; fin+5s]` par passage, voitures illisibles comprises
  - **Liste des engagés** optionnelle (bonus ou mode strict)
  - **Mode Photos** : décision propre (pas le vote multi-frames de la vidéo) — fiabilité
    par accord entre variantes d'image, sans hésitation entre deux numéros ; une photo
    avec plusieurs voitures fiables est copiée dans chaque dossier
- Monteur automatique dans `montage.py` : découpe détectée par YOLO + assemblage
- Review IA (`review_ai.py`) : re-vérification des cas douteux par un VLM (Gemini)
- Licence signée (`licensing.py`, Ed25519) : voir `src/edition.py` — le même code
  source produit deux éditions (voir plus bas)
- **UI desktop (CustomTkinter)**, éclatée en modules dans `src/` :
  - `app_ctk.py` : fenêtre principale (connexion/licence, sidebar) — point d'entrée
  - `pages/classify.py`, `pages/review.py`, `pages/montage_page.py`, `pages/help.py`
  - `theme.py`, `app_common.py`, `widgets.py` : utilitaires partagés
- Tests (`tests/`, pytest) sur la logique critique du moteur (normalisation,
  fusion de passages, vote multi-frames) — voir section Tests plus bas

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
3. Lancement de l'application (`src/app_ctk.py`)

## Deux éditions, un seul code source

`src/edition.py` (`LICENSE_REQUIRED`) détermine si l'app exige une connexion
avec abonnement (édition vendue) ou tourne directement sans compte (édition
de confiance, ex: beta/ami) — voir le commentaire en tête de ce fichier.
La bascule se fait **à la compilation**, jamais lisible/modifiable par
l'utilisateur final (ce serait un contournement trivial de la licence).

## Build Windows (installeur, sans Python chez le client)

```bash
build_windows_exe.bat            # edition "licensed" (par defaut)
build_windows_exe.bat free       # edition "free" (sans connexion)
```

Génère `dist\RallyeClassifierSetup.exe` (ou `..._libre.exe`) : un vrai
installateur (Inno Setup — raccourcis, désinstalleur, exclusion Windows
Defender automatique). Le client double-clique, suit l'assistant, aucune
installation de Python requise (PyInstaller embarque tout).

## CI/CD (GitHub Actions)

- **CI** (`.github/workflows/ci.yml`) : à chaque push sur `main` et chaque
  pull request touchant `classifier/` → analyse statique (pyflakes) puis tests.
- **Livraison** (`.github/workflows/build-windows.yml`) : compile
  l'installateur sur un runner Windows et le publie dans les **Releases** du
  dépôt (pas en artefact : les artefacts comptent dans le quota de stockage).
  - Version officielle : `git tag v1.2.0 && git push origin v1.2.0` → release
    `v1.2.0` avec les deux éditions.
  - Build de test : `gh workflow run "Build Windows EXE" -f edition=free` →
    pré-release `build-<n>` (les 5 dernières sont conservées).
- **Dependabot** propose chaque mois la mise à jour des actions GitHub.

## Tests

```bash
pip install -r dev-requirements.txt
python -m pyflakes src tests
pytest tests/ -v
```

Couvre la logique la plus critique et la moins visible en test manuel :
normalisation/validité des numéros, fusion des passages, vote multi-frames
(scoring, bonus/malus liste de départ, arrêt anticipé...), liste des engagés,
options Déplacer/Arrêter du moteur, déplacement de clips dans Vérifier,
mesures et banc d'essai, et démarrage complet de l'interface.

## Paramètres réglables dans l'interface

Tous regroupés dans des volets dépliables (valeurs par défaut entre parenthèses) :

**Paramètres de détection**
- Images analysées/seconde (0 = automatique)
- Confiance YOLO mini (0.20)
- Netteté mini (15) : seuil en dessous duquel un crop est jugé flou
- Images mini fiable (2) : sinon le numéro va dans `_A_VERIFIER/` (vidéo uniquement)
- Multi-passages (activé) + écart entre passages (2 s)

**Sortie vidéo**
- Ranger les vidéos (activé)
- Marge des clips (5 s)
- Déplacer au lieu de copier (désactivé) — attention : retire l'original
  (sauf vidéo à plusieurs passages : découpée en clips, l'original est conservé)

**Liste des engagés** : upload d'un CSV/txt/PDF (1 numéro par ligne) + mode strict optionnel

**Montage automatique** : découpe détectée par YOLO, une carte de présentation générée

Le modèle YOLO se choisit dans la liste (fichiers `.pt` de `src/models`).

## Dossiers de sortie produits

- `<numéro>/` : crop, frame pleine, et vidéo/clip(s) du numéro
- `_A_VERIFIER/<numéro>/` : numéros détectés mais peu fiables (à valider)
- `_SANS_RESULTAT/` : vidéos sans numéro lisible
- `_MONTAGES/<numéro>.mp4` : montages (si activé)
- `_MESURES.json` : temps par étape (décodage, Apex, OCR, rangement, ffmpeg…),
  compteurs et résultat brut du moteur, par fichier (lu par `src/bench.py`).
  Les montages écrivent les leurs dans `~/.rallye_classifier/mesures_montage/`.

## Banc d'essai (comparer deux versions)

Un jeu de test figé, jamais utilisé pour l'entraînement : 2-3 rallyes,
150-300 vidéos + quelques dizaines de photos.

1. Trier le jeu avec l'app dans un dossier de sortie **vide** (« Reprendre »,
   « Déplacer » et la review IA décochés).
2. Tout corriger dans **Vérifier** : plus rien dans `_A_VERIFIER`, les
   fichiers sans voiture dans `_SANS_RESULTAT`.
3. Générer la vérité, puis la relire (colonne `alerte`, voiture oubliée dans
   une vidéo copiée entière, `entree_s`/`sortie_s` sur 30-50 voitures) :
   ```bash
   python src/bench.py verite <sortie_corrigee> -o verite.csv
   ```
4. À chaque nouvelle version, trier dans un nouveau dossier vide puis :
   ```bash
   python src/bench.py evaluer <sortie> --verite verite.csv --details details.csv
   python src/bench.py comparer <sortie_reference> <sortie_nouvelle> --verite verite.csv
   ```
   Sous-ensemble rapide (~20 fichiers, toujours les mêmes) pour le développement :
   `python src/bench.py rapide <videos> <videos_rapide> --verite verite.csv`.

## Modeles YOLO

Depose tes modeles `.pt` dans `src/models`.
L'application affiche automatiquement la liste de ces modeles.
