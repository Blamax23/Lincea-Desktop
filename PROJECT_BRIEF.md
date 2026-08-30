# Adrille Rallye — brief complet du projet

> Ce document remplace `ROADMAP.md` (obsolète, décrivait un plan antérieur
> avec une stack différente). À utiliser pour remettre à jour n'importe qui
> (toi, un collaborateur, une IA) sur l'état réel du projet sans relire tout
> l'historique. Le suivi détaillé des tâches restantes vit dans
> `PRODUCTION_CHECKLIST.md` — ce document-ci donne la vision et le contexte.

---

## 1. Le pitch

**Adrille Rallye** est un SaaS pour les vidéastes (et maintenant photographes)
de rallye automobile. Sur un rallye, un vidéaste filme des centaines de
passages de voitures et doit ensuite trier manuellement chaque vidéo par
numéro de course pour la livrer au bon pilote — un travail qui prenait des
**jours**. Notre app desktop fait ce tri **automatiquement** (détection +
lecture du numéro par IA), fait tomber ce temps à **moins de 2 heures**, et
génère en plus un **montage automatique** par voiture.

Le produit a deux faces :
1. **Un outil vendu en abonnement** aux vidéastes/photographes (l'app
   desktop).
2. **Une boutique en ligne** où les pilotes/fans retrouvent leur voiture et
   achètent leur montage — pour le pote qui a initié le projet et qui compte
   l'utiliser pour son propre site (`adrillerallye.com`).

**Argument clé du produit** : tout le calcul (détection, lecture, montage) se
fait **en local, sur la machine du client, sans connexion internet requise**.
Le cloud ne sert qu'à la licence, à la vérification IA optionnelle, et à la
vente en ligne des montages. C'est un vrai avantage terrain (souvent sans
réseau) et un argument de confidentialité (les vidéos ne quittent pas la
machine du vidéaste, sauf s'il choisit de vendre).

---

## 2. Les deux bases de code

```
Rallye/
├── classifier/     -> app desktop PRODUIT (avec auth + licence, vendue en abonnement)
├── ARDesktop/      -> copie figée SANS auth, livrée au pote pour un usage immédiat
└── adrille-rallye/ -> site web (Next.js + Supabase + Stripe)
```

`ARDesktop` a été créé pour livrer tout de suite une version fonctionnelle au
pote pendant que `classifier` continue de recevoir l'auth/la licence/les
nouvelles fonctions. **Les deux ne sont pas synchronisées automatiquement** :
un changement fait dans l'un (ex. support `.mts`, correctifs de packaging)
doit être répercuté manuellement dans l'autre si on veut qu'il en profite.

---

## 3. L'app desktop — ce qui est fait

### Moteur de classification (`engine.py`)
- **YOLO** (Ultralytics) pour détecter la voiture + son numéro dans l'image,
  **PaddleOCR** pour lire le numéro sur le crop détecté.
- **Vote de consensus multi-frames** : un numéro doit être vu plusieurs fois,
  pondéré par la confiance de lecture (au carré) pour départager un numéro vu
  souvent mais lu mollement d'un numéro vu moins souvent mais lu parfaitement.
- **Échantillonnage temporel uniforme** des crops analysés (évite qu'un
  sticker/sponsor très net monopolise l'analyse au détriment du vrai numéro).
- **Liste des engagés** (CSV) en mode bonus ou strict.
- **Multi-passages** : une caméra fixe qui voit défiler plusieurs voitures sur
  une même vidéo est segmentée en passages distincts.
- **Mode Photos** (ajouté récemment) : pipeline dédié pour classer des photos
  individuelles (une seule observation, donc la fiabilité repose sur la
  confiance de lecture plutôt que sur le nombre de frames). Sélecteur visible
  🎥 Vidéos / 📷 Photos dans l'UI, qui masque les réglages sans rapport
  (multi-passages, cadence d'analyse) selon le mode choisi.
- **Reprise après interruption** : un fichier `_PROGRESS.json` mémorise les
  vidéos/photos déjà traitées, un crash/arrêt ne fait pas tout recommencer.
- **Récap CSV** exportable, reflétant l'état réel des dossiers (y compris
  après corrections manuelles).
- Formats vidéo supportés : `.mp4 .mov .avi .mkv .m4v .wmv .mpg .mpeg` +
  `.mts .m2ts .ts` (caméscopes AVCHD).
- **Accélération GPU** automatique (CUDA NVIDIA, MPS Apple Silicon) + export
  de modèle compilé (CoreML/OpenVINO) pour aller plus vite sans perdre en
  précision.

### Montage automatique (`montage.py`)
- Un montage par voiture : découpe automatique de chaque passage (marge
  avant/après réglable), carte de présentation générée pour le premier clip,
  concaténation ffmpeg.

### Review IA (`review_ai.py`)
- Un second passage par un VLM (Gemini) qui revérifie chaque numéro classé.
- Envoie désormais la **photo complète** (pas juste le crop) pour éviter les
  faux négatifs dus à un mauvais recadrage YOLO.
- Modèle IA sélectionnable dans l'UI (liste centralisée dans `ai_models.py`).

### Authentification & licence (`classifier/` uniquement, pas `ARDesktop/`)
- Écran de connexion complet (email/mot de passe via Supabase Auth).
- **Licence signée cryptographiquement (Ed25519)** : le serveur signe avec
  une clé privée, l'app vérifie avec la clé publique embarquée — un
  utilisateur ne peut pas éditer son cache local pour se débloquer des
  fonctions (testé : rejette un fichier trafiqué, une signature falsifiée).
- La licence encode le palier (Solo/Studio/Boutique) et ses fonctions
  (`tri`, `montage`, `site`), lues depuis l'abonnement Stripe réel côté
  serveur (`/api/license` sur le site).
- Verrouillage de fonctions dans l'UI (ex. Montage grisé sans le bon palier).

### Packaging Windows (`.exe`, PyInstaller)
Deux bugs sérieux résolus (bons à connaître si un jour le build recasse) :
- **Conflit de versions OpenCV** (`opencv-python` v5 vs `opencv-contrib-python`
  v4) → segfault au lancement. Fix : versions épinglées dans
  `requirements.txt`.
- **`paddlex[ocr]` manquant** → `DependencyError` au chargement de l'OCR (le
  paquet `paddleocr` n'installe pas ses extras). Fix : ajouté aux
  dépendances + `--copy-metadata` dans la commande PyInstaller (PaddleX
  vérifie les dépendances via les métadonnées pip, que PyInstaller n'embarque
  pas par défaut).

### UI (CustomTkinter)
- Thème rouge mat, clair/sombre/système, page d'aide, disposition à 2
  colonnes (réglages à gauche, exécution/logs à droite).

---

## 4. Le site web (`adrille-rallye/`) — ce qui est fait

**Stack** : Next.js 16 (App Router, "middleware" renommé "Proxy" dans cette
version), React 19, Supabase (auth + DB Postgres + RLS), Stripe, Tailwind.

### Authentification
- Inscription / connexion / déconnexion / **mot de passe oublié** (flux
  complet avec échange de code PKCE via `/auth/confirm`).

### Compte (`/compte`, 3 onglets)
- **Informations** : email et mot de passe modifiables, résumé de
  l'abonnement.
- **Vos produits** : téléchargement de l'app desktop, verrouillé sans
  abonnement actif (route protégée `/api/download/[os]`, l'URL réelle n'est
  jamais exposée côté client).
- **Facturation** : historique des factures Stripe.

### Abonnements (Stripe)
- **Solo** (69€/mois) : tri seul.
- **Studio** (89€/mois) : tri + montage.
- **Boutique** (50€/mois + 15% de commission sur les ventes) : palier
  **caché**, jamais public, attribué à la main — réservé au pote pour éviter
  de mettre ses futurs clients vidéastes en concurrence directe avec lui.
- Upgrade/downgrade **sans double facturation** (bug identifié et corrigé —
  changer de palier modifie l'abonnement existant au lieu d'en créer un
  second).
- Webhook Stripe + **filet de sécurité** : si le webhook n'a pas encore
  traité l'événement (ex. `stripe listen` non lancé en local), la page compte
  synchronise directement depuis Stripe au retour de paiement.
- RLS Supabase : bug trouvé et corrigé (policy de lecture manquante sur
  `videographer_subscription`, qui faisait que l'abonnement payé
  n'apparaissait jamais côté lecture même si l'écriture avait réussi).

### Boutique — vente aux pilotes/fans (pivot récent)
Décision produit importante : on ne vend **plus** les passages à l'unité
(ça aurait permis de ne vendre que 2 clips sur 5, par exemple) mais **un
montage complet par voiture** (tous ses passages assemblés) — ça maximise la
vente et correspond à ce qu'un pilote veut réellement (toute sa course, pas
des bouts).
- **`/events`** : cartes de rallyes (design épuré, sans image, 4 par ligne),
  recherche dynamique par nom de rallye OU nom de pilote, pagination 20/page.
- **`/events/[id]`** : les montages en vente pour ce rallye (numéro + nom du
  pilote + miniature), pagination 20/page.
- **`/montage/[id]`** : à gauche un lecteur d'aperçu qui joue le montage et
  se **coupe automatiquement à la fin du premier passage** (façon app
  desktop), à droite les infos + le prix + le bouton d'achat.
- ⚠️ **Le paiement one-shot (achat à l'unité d'un montage) n'est pas encore
  branché** — le bouton existe mais affiche un message d'attente. Reste à
  construire (Stripe Checkout en mode paiement unique, pas abonnement).

### Mode vitrine
- Variable d'env `READONLY_MODE=1` bascule **tout le site** en navigation
  seule (bannière + bouton Acheter désactivé) — pensé pour mettre
  `adrillerallye.com` en ligne dès maintenant, avant que le paiement one-shot
  soit prêt, sans rien exposer de cassé au public.
- Un futur sous-domaine `disney.adrillerallye.com` sera un **projet
  totalement séparé** (pas ce codebase) — pas de code prévu ici pour lui.

### Base de données (schéma pensé, en partie implémenté)
`videographer`, `event`, `entry` (pilote, réutilisable entre rallyes),
`event_entry` (participation + numéro, propre à un rallye), `clip` (un
passage détecté), `media_asset`, `customer`, `plan`/`videographer_plan`,
`subscription`/`videographer_subscription`, `orders`, `order_item`,
`entitlement`, `source_video`, `ingestion_job`. RLS activée sur les tables
sensibles.

---

## 5. Modèle économique

| Palier | Prix | Public ? | Pour qui |
|---|---|---|---|
| Solo | 69€/mois | Oui | Tri seul |
| Studio | 89€/mois | Oui | Tri + montage |
| Boutique | 50€/mois + 15% commission | **Non, caché** | Le pote (revente de clips) |
| Achat pilote/fan | prix fixé par rallye | Oui | Un montage = toutes les passes d'une voiture |

---

## 6. Ce qui reste avant la mise en prod

Le détail complet et cochable vit dans **`PRODUCTION_CHECKLIST.md`** — en
résumé, les gros chantiers :

1. **Domaine** : `adrillerallye.com` n'est toujours pas enregistré (NXDOMAIN).
2. **Déploiement Vercel** + variables d'environnement de prod (tout tourne en
   local/test pour l'instant).
3. **Stripe en mode live** (clés, prix, webhook, portail client — tout est en
   mode test aujourd'hui).
4. **Héberger les builds desktop** (R2/GitHub Releases) pour que le
   téléchargement depuis le site fonctionne réellement.
5. **Clé Gemini partagée** : la review IA affiche "incluse dans
   l'abonnement" mais utilise en réalité une clé personnelle en local — il
   faut faire passer les appels par un endpoint serveur pour que ce soit vrai
   pour tous les abonnés.
6. **Paiement one-shot boutique** (achat d'un montage par un pilote/fan) —
   pas encore branché.
7. **Mentions légales / CGV / RGPD** — rien n'existe.
8. **Palier Boutique** : attribution manuelle + suivi de la commission (15%)
   pas encore construits (juste prévus en base).
9. *(Confort, pas bloquant)* emails transactionnels de cycle de vie
   (bienvenue, fin d'essai...), sous-domaines easter eggs pour rire.

---

## 7. Décisions déjà tranchées (pour éviter de les rouvrir)

- **Pas de brevet** : un logiciel n'est pas brevetable en France/UE en tant
  que tel, et ce projet n'a de toute façon pas l'originalité technique
  requise. Protection réelle : droit d'auteur (automatique), secret des
  affaires (repo privé), marque déposée à l'INPI, CGU solides.
- **CustomTkinter reste le bon choix** pour l'UI desktop : tous les bugs de
  packaging rencontrés venaient de la stack ML (OpenCV/PaddleOCR/Torch), pas
  du framework graphique — changer de framework n'aurait rien réglé.
- **Vente par montage complet**, pas par clip à l'unité (voir section 4).
- **Boutique = palier caché**, jamais en self-service, pour ne pas mettre les
  futurs clients vidéastes en concurrence avec le pote.
