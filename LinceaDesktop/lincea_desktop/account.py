"""Connexion au compte Lincea et licence de l'app.

Remplace, pour Lincea Desktop, la connexion de classifier/src/licensing.py
(qui vise encore les anciens serveurs) sans la modifier : on reprend sa
classe License, son fichier de cache et sa verification de signature
(Ed25519, meme cle publique), mais on parle au site Lincea :

1. Supabase Auth (e-mail + mot de passe de l'app) -> access_token + refresh_token ;
2. GET /api/license avec les en-tetes X-Lincea-* (compte des postes) ;
3. 409 postes_atteints -> message clair (liberer un poste dans « Mon espace »).

Le refresh_token est garde a part (session.json) : il sert a renouveler
l'access_token (valable ~1 h) quand le site repond 401.
"""
import json
import os
from datetime import datetime, timezone

import licensing
from log_setup import get_logger

from . import site_api

log = get_logger("desktop")

# Projet Supabase du site Lincea : valeurs PUBLIQUES (URL du projet, cle
# « publishable » destinee aux clients). Surchargeables pour le developpement
# local (LINCEA_SUPABASE_URL=http://127.0.0.1:54421).
SUPABASE_URL = "https://zjibgmwknqfmzjhraihk.supabase.co"
SUPABASE_ANON_KEY = "sb_publishable_0IcpwSv_tqjTFgLMTaSo5A_K4i5iGdm"

# Cle PUBLIQUE de signature des licences du site Lincea (Ed25519, SPKI DER en
# base64). Elle est la jumelle de LICENSE_PRIVATE_KEY_B64 (secret Vercel) et
# remplace, pour Lincea Desktop, celle du moteur classifier (ancien serveur).
LICENSE_PUBLIC_KEY_B64 = "MCowBQYDK2VwAyEA1vfdMQ7yjXyHCgJz26KJM4zB2GHpykZeW94ym9LF1A8="
licensing.LICENSE_PUBLIC_KEY_B64 = LICENSE_PUBLIC_KEY_B64

SESSION_FILE = licensing.CACHE_DIR / "session.json"
ACCOUNT_PATH = "fr/account"


class LoginError(Exception):
    """Message affichable tel quel."""


def _supabase():
    base = os.environ.get("LINCEA_SUPABASE_URL", SUPABASE_URL).rstrip("/")
    return base, os.environ.get("LINCEA_SUPABASE_ANON_KEY", SUPABASE_ANON_KEY)


def _auth(grant: str, payload: dict) -> dict:
    """Appel Supabase Auth ; renvoie la session ou leve LoginError."""
    base, anon = _supabase()
    try:
        res = site_api.request("POST", f"{base}/auth/v1/token?grant_type={grant}",
                               body=json.dumps(payload).encode(), content_type="application/json",
                               headers={"apikey": anon})
    except OSError as exc:
        raise LoginError(licensing._friendly_network_error(exc)) from exc
    if res.status in (400, 401):
        raise LoginError("Identifiants invalides." if grant == "password" else "Session expirée.")
    if res.status != 200 or not res.body.get("access_token"):
        raise LoginError(f"Erreur du serveur de connexion ({res.status}).")
    return res.body


# ── Session (refresh_token) ──────────────────────────────────────────────────
def _save_session(refresh_token: str) -> None:
    try:
        SESSION_FILE.write_text(json.dumps({"refresh_token": refresh_token}), encoding="utf-8")
    except OSError:
        log.exception("Session non enregistree (%s)", SESSION_FILE)


def _refresh_token() -> str:
    try:
        return json.loads(SESSION_FILE.read_text(encoding="utf-8")).get("refresh_token", "")
    except (OSError, ValueError):
        return ""


def refresh_session(lic: licensing.License):
    """Nouvel access_token pour `lic` (apres un 401). Renvoie le jeton, ou ""
    si la session ne peut pas etre renouvelee (hors ligne, deconnecte...)."""
    rt = _refresh_token()
    if not rt:
        return ""
    try:
        auth = _auth("refresh_token", {"refresh_token": rt})
    except LoginError as exc:
        log.info("Session non renouvelee : %s", exc)
        return ""
    lic.token = auth["access_token"]
    _save_session(auth.get("refresh_token") or rt)
    licensing._save(lic)
    return lic.token


# ── Connexion ────────────────────────────────────────────────────────────────
def login(email: str, password: str) -> licensing.License:
    email = (email or "").strip()
    if not email or not password:
        raise LoginError("E-mail et mot de passe requis.")
    if licensing._mode() == "mock":
        return licensing.login(email, password)

    auth = _auth("password", {"email": email, "password": password})
    lic = fetch_license(auth["access_token"], email)
    licensing._save(lic)
    _save_session(auth.get("refresh_token", ""))
    return lic


def fetch_license(token: str, email: str = "") -> licensing.License:
    try:
        res = site_api.request("GET", "/api/license", token=token)
    except OSError as exc:
        raise LoginError(licensing._friendly_network_error(exc)) from exc
    if res.status == 409:
        n = res.body.get("max_devices")
        limit = f"{n} poste{'s' if n != 1 else ''}" if isinstance(n, int) else "le nombre de postes"
        raise LoginError(f"Ton offre est limitée à {limit} et ils sont tous utilisés. "
                         "Libère un poste dans « Mon espace » sur lincea.app, puis reconnecte-toi.")
    if res.status == 403:
        raise LoginError("Aucun abonnement actif sur ce compte. Abonne-toi sur lincea.app.")
    if res.status == 401:
        raise LoginError("Session refusée par le serveur. Reconnecte-toi.")
    if res.status != 200:
        raise LoginError(f"Licence indisponible (erreur {res.status}).")

    jwt = res.body.get("license_jwt") or ""
    claims = licensing.verify_license_jwt(jwt)
    if claims is None:
        raise LoginError("Licence non signée ou signature invalide.")
    features, exp = claims.get("features") or [], claims.get("exp")
    if not features or not exp:
        raise LoginError("Licence invalide renvoyée par le serveur.")
    return licensing.License(
        email=claims.get("email") or email, plan=claims.get("plan") or "—", features=features,
        expires_at=datetime.fromtimestamp(float(exp), timezone.utc).isoformat(),
        token=token, jwt=jwt)


def logout() -> licensing.License:
    licensing.logout()
    try:
        SESSION_FILE.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        log.exception("Suppression de %s impossible", SESSION_FILE)
    return licensing.License()
