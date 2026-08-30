# Checklist avant mise en production

Tout ce qui a été identifié pendant le développement mais qui nécessite une
action manuelle de ta part (config externe, choix produit, clé à créer...).
Coché = fait par le code. Non coché = à toi de jouer.

## 🌐 Domaine & déploiement

- [ ] **Acheter/configurer `adrillerallye.com`** — actuellement NXDOMAIN (aucun
      DNS). Tant que ce n'est pas fait : aucun lien vers ce domaine ne marche
      (téléchargement app, contact@adrillerallye.com, endpoint de licence par
      défaut dans `licensing.py`).
- [ ] **Déployer `adrille-rallye/` sur Vercel** (ou équivalent).
- [ ] Une fois déployé, **pointer le domaine vers Vercel** (DNS chez le
      registrar) et configurer le domaine custom dans Vercel.
- [ ] **Mode vitrine temporaire** (le temps que le paiement soit prêt) — le
      code est déjà prêt (`lib/readonly-mode.ts`) : mettre `READONLY_MODE=1`
      dans les variables d'env **Vercel** fait passer TOUT `adrillerallye.com`
      en navigation seule (bannière + bouton Acheter désactivé). Le jour où tu
      ouvres les ventes : retirer cette variable (ou la mettre à `0`) et
      redéployer.
- [ ] **`disney.adrillerallye.com`** — sera un site à PART (projet séparé, pas
      ce codebase). Quand il sera prêt : soit un 2e projet Vercel avec ce
      sous-domaine précis rattaché, soit une redirection DNS vers un autre
      hébergeur. Aucun code à prévoir ici pour l'instant.

## 🔑 Variables d'environnement en production (Vercel)

Tout ce qui est dans `.env.local` n'existe que sur ta machine. Il faut les
recopier dans **Vercel → Settings → Environment Variables** :

- [ ] `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`
- [ ] `SUPABASE_SERVICE_ROLE_KEY` (secrète)
- [ ] `LICENSE_PRIVATE_KEY_B64` (secrète — signe les licences de l'app desktop)
- [ ] `STRIPE_SECRET_KEY`, `NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY`
- [ ] `STRIPE_WEBHOOK_SECRET` (⚠️ différent de celui de `stripe listen` en
      local — voir section Stripe ci-dessous)
- [ ] `STRIPE_PRICE_SOLO`, `STRIPE_PRICE_STUDIO`
- [ ] `NEXT_PUBLIC_SITE_URL` → l'URL réelle (`https://adrillerallye.com`)
- [ ] `DOWNLOAD_URL_MAC`, `DOWNLOAD_URL_WINDOWS` (voir section Téléchargements)

## 💳 Stripe — passage en mode LIVE

Tout ce qu'on a fait tourne en clés **test** (`sk_test_...`). Avant les
premiers vrais paiements :

- [ ] Basculer le compte Stripe en mode **Live** (bouton en haut du Dashboard).
- [ ] Recréer les **Produits/Prix** Solo (69€) et Studio (89€) en mode live —
      les `price_...` sont différents du mode test, remettre à jour
      `STRIPE_PRICE_SOLO`/`STRIPE_PRICE_STUDIO`.
- [ ] Récupérer les nouvelles clés **live** (`sk_live_...`, `pk_live_...`).
- [ ] Créer un **webhook en production** (Dashboard → Developers → Webhooks →
      Add endpoint) pointant vers `https://adrillerallye.com/api/stripe/webhook`,
      événements : `checkout.session.completed`, `customer.subscription.*`.
      Récupérer SON `whsec_...` (différent de celui de `stripe listen` local).
- [ ] Vérifier que le **Customer Portal** est activé et configuré (Dashboard →
      Settings → Billing → Customer portal) — nécessaire pour "Gérer mon
      abonnement" et le changement de palier.

## 🔐 Supabase Auth

- [ ] **Authentication → URL Configuration → Redirect URLs** : ajouter
      `https://adrillerallye.com/auth/confirm` (utilisé par le reset de mot de
      passe et la confirmation d'inscription).
- [ ] Vérifier si "Confirm email" doit être activé ou non en prod (actuellement
      testé avec, à décider pour la vraie UX d'inscription).
- [ ] (Optionnel mais recommandé) Personnaliser les **templates d'emails**
      Supabase (confirmation, reset mdp) — actuellement le design par défaut
      Supabase, pas la charte Adrille Rallye.
- [ ] (Optionnel) Configurer un **SMTP custom** (ex. Resend) pour que les
      emails partent de `@adrillerallye.com` au lieu du domaine Supabase par
      défaut — meilleure délivrabilité et image plus sérieuse.

## 📦 Téléchargements de l'app desktop

- [ ] Héberger les builds (`.exe` Windows, `.dmg`/zip Mac) quelque part
      (Cloudflare R2, GitHub Releases, S3...).
- [ ] Renseigner `DOWNLOAD_URL_MAC` / `DOWNLOAD_URL_WINDOWS` avec les vraies
      URLs. Tant que c'est vide, la page compte affiche "Bientôt disponible".
- [ ] **Rebuild l'app `classifier` (avec licence)** — le dernier build/test
      Windows complet remonte à AVANT l'ajout du mode Photo et de la licence
      signée. Refaire un `build_windows_exe.bat` propre et le tester avant de
      livrer.
- [ ] Réfléchir à la signature de code (Apple notarization ~99$/an, certificat
      Windows ~200-400€/an) si tu veux éviter les avertissements
      Gatekeeper/SmartScreen aux clients payants (pas bloquant pour démarrer).

## 🤖 Review IA — clé partagée

- [ ] **Non résolu** : la Review IA (Gemini) lit actuellement une clé
      `GEMINI_API_KEY` dans le `.env` LOCAL de chaque utilisateur (la tienne).
      L'app affiche "✓ Incluse dans l'abonnement" mais rien ne distribue
      réellement une clé partagée aux clients — il faut soit :
      (a) faire passer les appels Review IA par un endpoint serveur (le
      backend appelle Gemini avec TA clé, l'app desktop n'a plus besoin d'en
      connaître une), soit (b) accepter que chaque client doive fournir la
      sienne (moins bon pour l'argument "inclus dans l'abonnement").
      → Recommandé : (a), mais pas fait.

## ⚖️ Légal

- [ ] **Mentions légales / CGV / politique de confidentialité** — rien
      n'existe encore. Obligatoire en France pour un site marchand avec
      abonnement (SaaS + paiement CB).
- [ ] Vérifier la conformité RGPD (données stockées : email, vidéos/photos si
      un jour uploadées, paiements via Stripe).

## 🏪 Palier Boutique (pour ton pote, non public)

- [ ] Le palier `boutique` existe en base (SQL) mais rien n'est branché côté
      attribution manuelle ni suivi de commission (15%). À construire quand le
      premier vidéaste Boutique sera prêt.

## ✨ Nice-to-have (pas bloquant pour lancer)

- [ ] Emails transactionnels de cycle de vie (bienvenue, J-3 avant fin
      d'essai, abonnement annulé) — Resend + React Email, jamais commencé.
- [ ] Sous-domaines easter eggs — pure fun, aucun impact business.

---

## Ce qui est FAIT et vérifié (pour référence)

- Auth Supabase (inscription/connexion/déconnexion/reset mot de passe)
- Abonnements Stripe (checkout, upgrade/downgrade sans double facturation,
  portail, webhook + filet de sécurité anti-décalage)
- Page compte à onglets (Informations, Produits, Facturation)
- Licence desktop signée (Ed25519) — résiste à l'édition manuelle du cache
- App desktop : mode Vidéos + mode Photos, reprise après arrêt, récap CSV
- RLS sur `videographer`, `videographer_subscription`, `videographer_plan`
