# Lincea Desktop

Nouvelle interface de l'application, dans la direction artistique du site
(`Lincea/`) : fenêtre native **pywebview**, interface **HTML/CSS/JS**, moteur
Python **inchangé**.

Le moteur n'est pas recopié : il est importé depuis `../classifier/src`
(`engine.py`, licence, review IA, mesures…). L'interface CustomTkinter
actuelle reste utilisable pendant la migration.

## Lancer

```bash
./lancer_mac.command
```

ou, avec l'environnement du moteur :

```bash
../classifier/.venv/bin/python app.py
LINCEA_DEBUG=1 ../classifier/.venv/bin/python app.py   # + inspecteur web
```

## Organisation

| Fichier | Rôle |
|---|---|
| `app.py` | crée la fenêtre et branche l'API |
| `lincea_desktop/api.py` | méthodes appelées par l'interface (`window.pywebview.api.*`) |
| `lincea_desktop/sort_job.py` | page Trier côté Python : réglages → paramètres du moteur, exécution, événements |
| `lincea_desktop/verify.py` | page Vérifier : arbre du dossier trié, déplacer / confirmer / annuler / supprimer |
| `lincea_desktop/montage_engine.py` | moteur du montage : passages repris du tri, détection allégée, modes Rapide (vidéo copiée, bords réencodés) et Compact, fondus partout, volume égalisé par clip, assemblage sans accroc, coupes à la main |
| `lincea_desktop/card.py` | carte de présentation (même mise en page que l'aperçu de la page Monter) |
| `lincea_desktop/montage_job.py` | page Monter : clips d'un numéro, sortie `_MONTAGES/`, logo, lancement |
| `lincea_desktop/account.py` | connexion au site Lincea : licence signée, postes (409), renouvellement de session |
| `lincea_desktop/site_api.py` | appels au site : adresse de base, en-têtes `X-Lincea-*`, identifiant du poste |
| `lincea_desktop/reports.py` | « Signaler un problème », erreurs et plantages : consentement, nettoyage, file locale, envoi |
| `lincea_desktop/winsupport.py` | Windows : consoles masquées, fichiers lus sans verrou, nouvel essai si un fichier est occupé, noms réservés |
| `lincea_desktop/selftest.py` | `--autotest` : vérification de l'exe compilé (CI) |
| `lincea_desktop/media_server.py` | serveur local (127.0.0.1 + jeton) des vidéos, crops et vignettes |
| `ui/index.html`, `app.css`, `app.js` | interface (polices embarquées dans `ui/fonts`) |
| `ui/mock.js` | fausse API : ouvrir `ui/index.html?mock` dans un navigateur pour travailler le rendu |

Le moteur envoie ses événements dans une file ; l'interface la relit 4 fois
par seconde pendant un traitement, et n'anime rien tant qu'il tourne.

## État

- [x] Coquille : connexion, barre latérale, compte, navigation (⌘1-⌘2-⌘3)
- [x] Trier : vidéos/photos, dossiers, modèle, liste des engagés,
      multi-passages, paramètres avancés et préréglages, review IA, exécution
      en direct, récapitulatif ; réglages mémorisés
      (`~/.rallye_classifier/lincea_desktop.json`)
- [x] Vérifier : lecture des vidéos dans l'app, zone lue par Lincea, « C'est bien
      le N » en un geste, numéro tapé au clavier, « Aucune voiture », annuler,
      compteur « à vérifier » jusqu'à zéro ; ↑↓ dossiers, ←→ fichiers ; nom de
      dossier libre (ex. `09TRD`)
- [x] Monter : clips réordonnables (glisser-déposer), carte de présentation avec
      aperçu fidèle (numéro, logo, fondu), coupe avant / après ou coupes à la main
      (frise par clip), modes Rapide et Compact, fondus, volume égalisé, export dans `_MONTAGES/`
- [x] Aide : démarrage en 3 étapes, dossiers, raccourcis, questions fréquentes
- [x] Signaler un problème : message, captures d'écran (coller ⌘V / Ctrl+V,
      glisser, choisir ; 3 au plus, 1920 px, JPEG ~80, 1,5 Mo), aperçu exact
      de l'envoi, journal joint au choix ; plantages et erreurs captés puis montrés avant envoi (ou
      envoyés seuls si l'utilisateur le choisit) ; accord RGPD non coché par
      défaut, retirable. Contrat : `Lincea/docs/api-app.md`
- [x] Installateur Windows (PyInstaller + Inno Setup), comme RallyeClassifier
- [ ] Build Mac

## Installateur Windows

Même fonctionnement que l'installateur de RallyeClassifier (`app_ctk.py`).

**Par la CI** (`.github/workflows/build-lincea-desktop.yml`), publié en GitHub Release :

```bash
git tag desktop-v1.0.0 && git push origin desktop-v1.0.0      # version officielle (2 éditions)
gh workflow run build-lincea-desktop.yml -f edition=free       # build de test
```

**En local, sur un PC Windows** : `build_windows.bat` (ou `build_windows.bat free`) →
`dist\LinceaSetup.exe`. Prérequis : Python 3.11 (`py`), Inno Setup 6 (`ISCC` dans le PATH).

Étapes : tests sous Windows → PyInstaller (`Lincea.spec`) → `Lincea.exe --autotest`
(l'exe compilé vérifie qu'il charge tout : interface, ffmpeg, moteur, YOLO, OCR,
WebView2) → installateur (`installer.iss`). L'installateur ajoute Microsoft Edge
WebView2 s'il manque, et l'exclusion Windows Defender.

L'édition (avec ou sans connexion) et la version sont figées dans
`lincea_desktop/edition.py` et `lincea_desktop/version.py` le temps du build ;
`classifier/` n'est jamais modifié.

## Banc d'essai (édition libre)

Dans Vérifier, le bouton « Banc d'essai » n'existe que dans l'édition libre (`LICENSE_REQUIRED = False`) :
il compare le tri de plusieurs modèles sur les mêmes vidéos (`lincea_desktop/benchmark.py`, calcul de
`classifier/src/bench.py`). Procédure : trier avec le modèle de référence dans un dossier vide, tout corriger
dans Vérifier (ce dossier est la vérité, `_BANC/verite.csv`), trier les mêmes vidéos avec le nouveau modèle
dans un autre dossier vide, puis ajouter ce tri dans le banc d'essai. Le compte rendu (page HTML + `details.csv`)
est écrit dans `~/Lincea_benchmarks/`.

## Site Lincea

Adresse de base `https://lincea.app`. Pour tester contre le site en local :

```bash
LINCEA_BASE_URL=http://localhost:3001 LINCEA_SUPABASE_URL=http://127.0.0.1:54421 \
LINCEA_SUPABASE_ANON_KEY=<clé publishable locale> ../classifier/.venv/bin/python app.py
```

## Tests

```bash
../classifier/.venv/bin/python -m pytest tests -q
```
