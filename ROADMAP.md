# Plan de route — SaaS Tri Vidéo Rallye (Option 1)

> Modèle : app desktop (traitement 100 % local) + serveur mince (licence + metering) + Stripe.
> Cible initiale : 3 vidéastes (1 illimité 70 €, 2 limités 25 €).
> Principe : le compute (YOLO + PaddleOCR + vidéo) reste sur la machine du client. Le serveur ne voit que des compteurs.

---

## Phase 0 — Décisions & prérequis (avant de coder)

- [ ] Choisir un nom de produit + acheter le domaine (`tonapp.fr`, ~12 €/an chez OVH/Gandi).
- [ ] Créer un compte **Stripe** (mode test d'abord).
- [ ] Créer un compte **Cloudflare** (Workers + D1 gratuits) — ou Vercel.
- [ ] Vérifier auprès de l'URSSAF la classification **BIC (21,2 %)** vs **BNC (~26 %)** de l'activité.
- [ ] Confirmer le pricing avec le pote : 25 € limité / 70 € illimité. Définir la limite du tier « limité » (ex : 500 médias/mois).

---

## Phase 1 — Fiabiliser le moteur ✅ FAIT

Base de travail : `new/extract.py`. Validé ~99 % sur 90 vidéos (1 erreur + 1 à vérifier, désormais corrigés).

- [x] **Croisement liste de départ (CSV)** — `startlist.csv` optionnel, mode bonus (par défaut) ou strict. Désactivé si absent.
- [x] **Vote multi-frames** — décision par consensus (numéro le plus lu sur l'ensemble des frames), pondéré confiance + format + liste.
- [x] **Filtre de netteté** — variance du Laplacien : crops flous écartés, et la frame sauvegardée = la plus nette × confiance.
- [x] **Exiger une stabilité** — numéro vu sur ≥ `MIN_DISTINCT_FRAMES` frames distinctes, sinon rangé dans `_A_VERIFIER/` (au lieu d'un mauvais dossier).
- [x] **Fix normalisation `0B`** — préservation de la lettre suffixe (le `B` n'est plus transformé en `8`).
- [x] **Robustesse** — `resolve_model_path()` trouve `rallye.pt` automatiquement ; logs JSON enrichis.

### Ajouts au-delà du plan initial
- [x] **Multi-passages (caméra fixe)** — segmentation temporelle : N voitures par vidéo de 2h, chacune classée séparément. Mémoire bornée au passage courant.
- [x] **Sortie vidéo conforme au workflow** — 1 passage → vidéo entière dans le dossier du numéro ; N passages → un clip `[début−5s ; fin+5s]` par passage (ffmpeg). Flag `MOVE_VIDEO` (copie/déplacement).

### Reste à faire sur la Phase 1
- [ ] **Run réel** sur une longue vidéo caméra fixe pour calibrer `PASSAGE_GAP_SECONDS` et `VIDEO_MARGIN_SECONDS`.
- [ ] (Option) Mesure chiffrée avant/après avec un `ground_truth.csv` via `new/benchmark.py`.
- [ ] (Option) Importateur de liste d'engagés (PDF/texte brut → `startlist.csv`).

---

## Phase 2 — Packager l'app proprement (en cours)

Base : `classifier/` (Streamlit + lanceurs Win/Mac).

- [x] **Porter le moteur fiabilisé** dans `classifier/src/engine.py` (vote, netteté, stabilité, fix `0B`, multi-passages, sortie vidéo) sous forme paramétrable avec callbacks/stop.
- [x] **UI desktop native (CustomTkinter)** `classifier/src/app_ctk.py` — **2 pages** + sidebar + thème clair/sombre/système :
  - *Classer* : tri simplifié (pas de frames, écart entre passages, multi-passages), progression/logs.
  - *Montage* : éditeur — import dossier, infos (rallye/date/pilote/copilote/monteur/logo), clips réordonnables (▲▼), découpe début/fin par clip, aperçu miniatures, export du montage titré (carte d'intro générée).
  - Générateur de montage titré dans `montage.py` (`build_titled_montage` : intro PIL + découpe + normalisation 1080p + concat ffmpeg).
  - Limites v1 : aperçu = miniatures (pas de lecture live), réordonnancement par flèches (pas encore drag).
- [x] **Monteur auto** `classifier/src/montage.py` + option dans l'UI (montage par numéro, bouton dédié pour un dossier existant).
- [x] Router/tennis mis à jour pour transmettre tous les paramètres (`**engine_kwargs`).
- [x] README mis à jour (paramètres, dossiers de sortie, dépendance ffmpeg).
- [ ] **Tester l'app de bout en bout** sur `VideoAdrien/` (lancer Streamlit, vérifier tri + clips + montage).
- [ ] Vérifier que `build_windows_exe.bat` embarque `ffmpeg` (ou documenter son install côté ami).
- [ ] Champ de saisie **clé de licence** → reporté en Phase 5 (avec le serveur).
- [ ] Build installeurs + **GitHub Release** (nécessite une machine Windows pour l'exe).

---

## Phase 3 — Le serveur de licence + metering

Serverless (Cloudflare Workers + D1, gratuit). Le serveur ne voit jamais une vidéo.

- [ ] **Base de données** (Cloudflare D1 / KV) : 1 ligne par licence → { key, email, tier, used_this_month, period }.
- [ ] Endpoint `GET /verify?key=XXX` → `{ valid, tier, used, quota }`.
- [ ] Endpoint `POST /usage` (key, n) → incrémente le compteur, renvoie le total. **Vérifier le quota côté serveur** (le tier limité ne doit pas être contournable par comptage local).
- [ ] **Webhook Stripe** : souscription / changement de plan / paiement échoué / annulation → met à jour `tier` et `valid` en base.
- [ ] **Reset mensuel** des compteurs (le 1er du mois).

---

## Phase 4 — Stripe (paiement récurrent)

- [ ] Créer 2 produits : « Limité 25 €/mois » et « Illimité 70 €/mois ».
- [ ] Générer un **Payment Link** par produit.
- [ ] Brancher le webhook → serveur de licence (Phase 3).
- [ ] Flux client : paie via lien → reçoit sa clé de licence (manuel au début, automatisé ensuite par email).

---

## Phase 5 — Intégration côté app

Dans `classifier/src/app.py` :

- [ ] Au lancement : appel `GET /verify?key=...`.
  - Valide → l'app tourne (traitement local).
  - Invalide → écran « abonnement expiré, renouvelez sur tonapp.fr ».
- [ ] **Cache de la réponse 3-7 jours** (tolérer le travail hors-ligne sur le terrain).
- [ ] Avant chaque lot (tier limité) : demander au serveur « j'ai le droit de traiter ce lot ? » → quota OK/KO.
- [ ] Après traitement : `POST /usage` avec le nombre de médias traités.

---

## Phase 6 — Site & mise en ligne

- [ ] **Landing page** statique (Vercel/Netlify, gratuit, HTTPS auto) : pitch, captures, bouton « Télécharger » (GitHub Release) + boutons « S'abonner » (Payment Links).
- [ ] Brancher le domaine.
- [ ] (Option) Email pro `contact@tonapp.fr` (Zoho gratuit).
- [ ] Mentions légales / CGV minimales (auto-entrepreneur).

---

## Phase 7 — Lancement & itération

- [ ] Onboarder le pote (tier illimité) + ses 2 collègues (tier limité).
- [ ] Récupérer leurs retours réels sur une vraie épreuve.
- [ ] Corriger les bugs de terrain (formats vidéo, perfs, faux positifs).
- [ ] Suivre : taux de réussite réel, temps gagné, satisfaction.

---

## Sécurité / anti-crack (à garder en tête, NE PAS sur-investir maintenant)

- Tout check local est contournable (Python décompilable). À 3 potes de confiance : **risque ~nul**, ne mets aucune protection lourde.
- Le tier « limité » est le plus exposé → quota vérifié **côté serveur** (Phase 3/5).
- Si croissance : obfuscation (PyArmor/Nuitka) + lier une config essentielle au serveur.
- Protection ultime = déplacer de la valeur côté serveur (cf. évolution vers galerie / cloud). Ne pas durcir le desktop à l'excès.

---

## Économie (rappel)

| Scénario | Revenu | Coûts (URSSAF + Stripe + infra) | Marge nette |
|---|---|---|---|
| 3 contacts (1×70 + 2×25) | 120 € | ~35 € | **~85 €/mois** |
| 10 clients (3×70 + 7×25) | 385 € | ~110 € | **~275 €/mois** |
| 30 clients (8×70 + 22×25) | 1 110 € | ~315 € | **~795 €/mois** |

Coûts fixes ~plats → la marge grimpe vite avec le nombre de clients.
TVA : aucune (franchise en base, loin du seuil ~37 500 €).

---

## Ordre de priorité recommandé

1. **Phase 1** (fiabilité) — sans ça, le produit ne vaut pas 25 €.
2. **Phase 4 + 3** (Stripe + serveur) — le cœur du récurrent.
3. **Phase 5 + 2** (intégration + packaging).
4. **Phase 6** (site) — peut être minimal au début (même un lien Stripe + un zip suffisent pour les 3 premiers).
5. **Phase 7** (lancement).

> Astuce : pour les **3 premiers clients**, tu peux sauter la landing page et la clé automatisée — leur envoyer le zip + le Payment Link à la main. Le « vrai » setup (site, automatisation) vaut le coup une fois la fiabilité prouvée.
