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
| `lincea_desktop/montage_job.py` | page Monter : clips d'un numéro, sortie `_MONTAGES/`, logo, lancement |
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
      aperçu fidèle, logo, découpe, export dans `_MONTAGES/`
- [x] Aide : démarrage en 3 étapes, dossiers, raccourcis, questions fréquentes
- [ ] Build PyInstaller Mac / Windows

## Tests

```bash
../classifier/.venv/bin/python -m pytest tests -q
```
