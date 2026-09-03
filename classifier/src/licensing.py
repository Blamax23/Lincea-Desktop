"""Licence / abonnement de l'app desktop.

- login(email, password) authentifie le vidéaste et récupère sa licence
  (plan + features + date d'expiration).
- La licence est mise en CACHE localement -> l'app fonctionne HORS-LIGNE
  jusqu'à l'expiration (respecte l'atout « sans internet »).
- License.has(feature) verrouille les fonctions selon l'offre.

Deux modes, choisis automatiquement :
- "real" : si SUPABASE_URL + SUPABASE_ANON_KEY sont définis (auth Supabase, +
           endpoint LICENSE_ENDPOINT optionnel pour le plan/features).
- "mock" : sinon -> login accepte tout, licence de dev complète. Permet de
           développer l'UI AVANT que le backend existe (comme lib/db.ts côté web).

⚠️ Sécurité : ce module fait confiance à la réponse serveur (HTTPS). Pour rendre
le cache infalsifiable hors-ligne, le backend devra à terme SIGNER la licence
(JWT) et on vérifiera la signature ici. Voir la note en fin de fichier.
"""
import os
import json
import ssl
import socket
import base64
import urllib.request
import urllib.error
from pathlib import Path
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone, timedelta

from log_setup import get_logger

log = get_logger("licensing")

CACHE_DIR = Path.home() / ".rallye_classifier"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
LICENSE_FILE = CACHE_DIR / "license.json"

# Durée de validité hors-ligne du cache (le vidéaste doit se reconnecter avant).
OFFLINE_TTL_DAYS = float(os.environ.get("RALLYE_LICENSE_TTL_DAYS", "7"))
ALL_FEATURES = ["tri", "montage", "site"]

# Clé PUBLIQUE Ed25519 (SPKI/DER en base64) du serveur de licences.
# Sans danger à distribuer : elle ne permet que de VÉRIFIER une signature,
# jamais d'en produire une. La clé privée reste sur le serveur.
LICENSE_PUBLIC_KEY_B64 = "MCowBQYDK2VwAyEAYlzHbGNmh59Gt10R9a03Cmqx3II3F485kNsz2Y+udk4="


@dataclass
class License:
    email: str = ""
    plan: str = ""
    features: list = field(default_factory=list)
    expires_at: str = ""   # ISO 8601 UTC
    token: str = ""        # access_token Supabase (preuve d'authentification)
    jwt: str = ""          # licence SIGNÉE (source de vérité)

    def is_valid(self) -> bool:
        # Mode développement explicite : on court-circuite la signature.
        if os.environ.get("RALLYE_LICENSE_MOCK") == "1" and self.jwt == "mock":
            exp = _parse_iso(self.expires_at)
            return exp is not None and datetime.now(timezone.utc) < exp
        # Sinon : la licence n'est valide que si sa SIGNATURE est vérifiée.
        # Éditer license.json à la main ne sert donc à rien.
        claims = verify_license_jwt(self.jwt)
        if claims is None:
            return False
        exp = claims.get("exp")
        return bool(exp) and datetime.now(timezone.utc).timestamp() < float(exp)

    def has(self, feature: str) -> bool:
        return self.is_valid() and feature in (self.features or [])

    def days_left(self) -> int:
        exp = _parse_iso(self.expires_at)
        if exp is None:
            return 0
        return max(0, (exp - datetime.now(timezone.utc)).days)


class LoginError(Exception):
    pass


# ── Vérification de la licence signée (Ed25519) ─────────────────────
def _b64url_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def verify_license_jwt(token: str):
    """Renvoie les claims si la signature est valide, sinon None."""
    if not token:
        return None
    try:
        from cryptography.hazmat.primitives.serialization import load_der_public_key
        from cryptography.exceptions import InvalidSignature

        header_b64, payload_b64, sig_b64 = token.split(".")
        pub = load_der_public_key(base64.b64decode(LICENSE_PUBLIC_KEY_B64))
        signing_input = f"{header_b64}.{payload_b64}".encode()
        try:
            pub.verify(_b64url_decode(sig_b64), signing_input)
        except InvalidSignature:
            return None
        return json.loads(_b64url_decode(payload_b64))
    except Exception:
        # Ne pas logger le token lui-meme (contenu signe mais pas a exposer
        # inutilement dans un fichier local) - juste le fait que ca a echoue.
        log.exception("Echec verification JWT licence (token malforme, cle absente, "
                      "cryptography manquant...)")
        return None


# ── Persistance ─────────────────────────────────────────────────────
def load() -> License:
    if LICENSE_FILE.is_file():
        try:
            d = json.loads(LICENSE_FILE.read_text(encoding="utf-8"))
            base = License()
            lic = License(**{k: d.get(k, getattr(base, k)) for k in base.__dict__})
            # On refabrique les champs À PARTIR des claims signés : même si le
            # fichier a été trafiqué, seules les valeurs signées font foi.
            claims = verify_license_jwt(lic.jwt)
            if claims is None:
                return License()
            lic.email = claims.get("email", "")
            lic.plan = claims.get("plan", "")
            lic.features = claims.get("features", [])
            exp = claims.get("exp")
            if exp:
                lic.expires_at = datetime.fromtimestamp(float(exp), timezone.utc).isoformat()
            return lic
        except Exception:
            log.exception("Echec lecture %s - repli sur non-connecte", LICENSE_FILE)
    return License()


def _save(lic: License) -> None:
    try:
        LICENSE_FILE.write_text(json.dumps(asdict(lic), ensure_ascii=False, indent=2),
                                encoding="utf-8")
    except Exception:
        log.exception("Echec ecriture %s - la licence ne sera pas persistee "
                      "(l'utilisateur devra se reconnecter)", LICENSE_FILE)


def logout() -> None:
    try:
        LICENSE_FILE.unlink()
    except FileNotFoundError:
        pass  # deja absent, rien a faire
    except Exception:
        log.exception("Echec suppression %s pendant la deconnexion", LICENSE_FILE)


# ── Configuration du serveur de licences ────────────────────────────
# Ces 3 valeurs sont PUBLIQUES (l'URL du projet, la clé "anon" destinée aux
# clients, l'URL de l'endpoint). On les code en dur volontairement : si elles
# venaient d'un .env, il suffirait de le supprimer pour retomber en mode mock
# et débloquer toutes les fonctions. Surchargeables pour le dev.
DEFAULT_SUPABASE_URL = "https://hpywqrjklfkildojqpun.supabase.co"
DEFAULT_SUPABASE_ANON_KEY = "sb_publishable_J9-koaYBJW8f4fAuggmHdQ_uEMlWvNP"
DEFAULT_LICENSE_ENDPOINT = "https://adrillerallye.com/api/license"


# ── Login ───────────────────────────────────────────────────────────
def _mode() -> str:
    # Le mock ne s'active QUE sur demande explicite (développement).
    # Il ne peut donc pas servir de contournement en supprimant un .env.
    return "mock" if os.environ.get("RALLYE_LICENSE_MOCK") == "1" else "real"


def login(email: str, password: str) -> License:
    email = (email or "").strip()
    if not email or not password:
        raise LoginError("Email et mot de passe requis.")

    if _mode() == "mock":
        # Licence de dev NON signée -> is_valid() la rejettera si un jour ce
        # chemin était atteint en production. Pour développer l'UI, exporter
        # aussi RALLYE_LICENSE_MOCK=1 côté vérification (voir is_valid).
        lic = License(email=email, plan="dev (mock)", features=list(ALL_FEATURES),
                      expires_at=_iso_in(OFFLINE_TTL_DAYS), token="mock", jwt="mock")
    else:
        lic = _login_supabase(email, password)

    _save(lic)
    return lic


def _friendly_network_error(exc: Exception) -> str:
    """Traduit une erreur reseau bas niveau (DNS, timeout, refus de connexion)
    en message comprehensible. Sans ca, l'utilisateur voit un errno brut du
    style '[Errno 8] nodename nor servname provided, or not known'."""
    msg = str(exc).lower()
    if isinstance(exc, socket.gaierror) or "nodename" in msg or "name or service not known" in msg:
        return "Serveur introuvable. Vérifie ta connexion internet (ou réessaie plus tard)."
    if isinstance(exc, TimeoutError) or "timed out" in msg:
        return "Le serveur ne répond pas (délai dépassé). Vérifie ta connexion internet."
    if "connection refused" in msg or "econnrefused" in msg:
        return "Le serveur a refusé la connexion. Réessaie plus tard."
    return f"Connexion impossible : {exc}"


def _login_supabase(email: str, password: str) -> License:
    base = os.environ.get("SUPABASE_URL", DEFAULT_SUPABASE_URL).rstrip("/")
    anon = os.environ.get("SUPABASE_ANON_KEY", DEFAULT_SUPABASE_ANON_KEY)
    endpoint = os.environ.get("LICENSE_ENDPOINT", DEFAULT_LICENSE_ENDPOINT)

    # 1) Authentification (email/mot de passe -> access_token)
    try:
        auth = _http_json(
            f"{base}/auth/v1/token?grant_type=password",
            data={"email": email, "password": password},
            headers={"apikey": anon, "Content-Type": "application/json"},
            method="POST",
        )
    except urllib.error.HTTPError as e:
        raise LoginError("Identifiants invalides." if e.code in (400, 401)
                         else f"Erreur serveur ({e.code}).")
    except Exception as e:
        raise LoginError(_friendly_network_error(e))

    token = auth.get("access_token", "")
    if not token:
        raise LoginError("Authentification refusée.")

    # 2) Licence (plan + features) : c'est le SERVEUR qui fait autorité.
    #    Aucun repli permissif ici -> pas d'abonnement = pas d'accès.
    try:
        data = _http_json(endpoint, headers={"Authorization": f"Bearer {token}",
                                             "apikey": anon})
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise LoginError("Aucun abonnement actif sur ce compte. "
                             "Abonne-toi sur adrillerallye.com.")
        if e.code == 401:
            raise LoginError("Session refusée par le serveur.")
        raise LoginError(f"Licence indisponible (erreur {e.code}).")
    except Exception as e:
        raise LoginError(_friendly_network_error(e))

    # On ne fait confiance QU'À la licence signée : les champs en clair
    # renvoyés à côté sont ignorés (ils ne servent qu'au debug serveur).
    license_jwt = data.get("license_jwt") or ""
    claims = verify_license_jwt(license_jwt)
    if claims is None:
        raise LoginError("Licence non signée ou signature invalide.")

    features = claims.get("features") or []
    exp = claims.get("exp")
    if not features or not exp:
        raise LoginError("Licence invalide renvoyée par le serveur.")

    expires_iso = datetime.fromtimestamp(float(exp), timezone.utc).isoformat()
    return License(email=claims.get("email") or email,
                   plan=claims.get("plan") or "—",
                   features=features, expires_at=expires_iso,
                   token=token, jwt=license_jwt)


# ── Utilitaires ─────────────────────────────────────────────────────
def _http_json(url, data=None, headers=None, method="GET", timeout=15):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        return json.loads(r.read().decode())


def _iso_in(days: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def _parse_iso(value: str):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


# ── Passer du mode "mock" au mode "real" ─────────────────────────────
# Renseigner ces 3 variables dans  ~/.rallye_classifier/.env  :
#
#   SUPABASE_URL=https://<projet>.supabase.co
#   SUPABASE_ANON_KEY=<cle anon>
#   LICENSE_ENDPOINT=https://adrillerallye.com/api/license
#
# L'endpoint (app Next : app/api/license/route.ts) valide le token, lit
# videographer_subscription et renvoie {plan, features, expires_at}.
# Sans abonnement actif -> 403 -> l'app refuse la connexion.
#
# Securite : le cache local (license.json) N'A PAS besoin d'etre protege
# en ecriture - il peut etre edite a la main sans consequence. load()
# reconstruit email/plan/features/expires_at UNIQUEMENT a partir des claims
# du JWT signe (Ed25519, verify_license_jwt) ; un fichier trafique est
# simplement ignore (repli sur License() non connectee) plutot que de faire
# confiance a son contenu. Teste : payload modifie, plan renomme, signature
# forgee -> tous rejetes ; le fichier hand-edited est bien ignore.
