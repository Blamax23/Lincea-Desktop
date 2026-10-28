"""TEMPORAIRE (beta) - A RETIRER QUAND LE SITE LINCEA SERA EN LIGNE.

En attendant l'API du site (POST /api/app/v1/reports), les remontees
(« Signaler un probleme », erreurs, plantages) partent sur un salon Discord
prive, par un webhook. Memes regles que pour le site (reports.py) : rien sans
consentement, donnees nettoyees, file locale et nouvel essai si hors ligne.

Le message Discord : un encadre (type, message, version, systeme, contexte,
reference R-XXXXXX affichee a l'utilisateur) et en pieces jointes l'extrait du
journal (trace Python en tete), le journal complet et les captures d'ecran.

Adresse du webhook, jamais dans git :
- variable d'environnement LINCEA_DISCORD_WEBHOOK (developpement) ;
- sinon lincea_desktop/_beta_secrets.py (WEBHOOK_URL = "..."), ecrit par la CI
  depuis le secret GitHub LINCEA_DISCORD_WEBHOOK, ignore par git.
Sans adresse, les remontees vont au site (comportement normal).

Pour retirer : supprimer ce module, son appel dans reports.deliver() (marque
« TEMPORAIRE »), l'etape « Salon Discord » du workflow et la mention beta du
texte d'accord (#r-beta, #crash-beta).
"""
import json
import os
import uuid
from urllib.parse import urlsplit

from log_setup import get_logger

from . import site_api

log = get_logger("desktop")

try:
    from ._beta_secrets import WEBHOOK_URL as _BUILT_IN   # ecrit par la CI, absent du depot
except ImportError:
    _BUILT_IN = ""

_HOSTS = {"discord.com", "discordapp.com", "canary.discord.com", "ptb.discord.com", "127.0.0.1", "localhost"}
COLORS = {"crash": 0xD7263D, "error": 0xE8A023, "feedback": 0x2F5BFF}
TITLES = {"crash": "💥 Plantage", "error": "⚠️ Erreur", "feedback": "💬 Signalement"}


def webhook_url() -> str:
    """Adresse du webhook si elle est valide (discord.com/api/webhooks/...), sinon ""."""
    url = (os.environ.get("LINCEA_DISCORD_WEBHOOK") or _BUILT_IN or "").strip()
    parts = urlsplit(url)
    if parts.hostname not in _HOSTS or "/api/webhooks/" not in parts.path:
        return ""
    if parts.scheme != "https" and parts.hostname not in ("127.0.0.1", "localhost"):
        return ""
    return url


def enabled() -> bool:
    return bool(webhook_url())


def _clip(text, n: int) -> str:
    text = str(text or "")
    return text if len(text) <= n else text[: n - 1] + "…"


def build_message(report: dict, reference: str) -> dict:
    """payload_json Discord : un encadre lisible (limites Discord respectees)."""
    kind = report.get("kind", "error")
    message = report.get("message", "")
    first, _, rest = message.partition("\n")
    ctx = report.get("context") or {}
    fields = [{"name": "Version", "value": _clip(report.get("app_version") or "?", 1024), "inline": True},
              {"name": "Système", "value": _clip(report.get("platform") or "?", 1024), "inline": True},
              {"name": "Poste", "value": site_api.device_id()[:8], "inline": True}]
    if report.get("error_type"):
        fields.append({"name": "Type", "value": _clip(report["error_type"], 1024), "inline": True})
    for k, v in list(ctx.items())[:18]:
        fields.append({"name": _clip(k, 256), "value": _clip(v if v not in ("", None) else "—", 1024),
                       "inline": True})
    # Le titre porte la 1re ligne : la description ne la repete pas, sauf si
    # elle est trop longue pour le titre (texte complet alors).
    description = rest.strip()
    if len(first) > 230:
        description = message
    embed = {
        "title": _clip(f"{TITLES.get(kind, kind)} · {first}", 256),
        "description": _clip(description, 4000) or None,
        "color": COLORS.get(kind, 0x888888),
        "fields": fields[:25],
        "footer": {"text": f"Référence {reference} · accord {report.get('consent', {}).get('version', '?')}"},
    }
    return {"username": "Lincea (bêta)", "embeds": [{k: v for k, v in embed.items() if v is not None}],
            "allowed_mentions": {"parse": []}}


def _multipart(payload: dict, files):
    boundary = f"----lincea{uuid.uuid4().hex}"
    parts = [(f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\n'
              f"Content-Type: application/json; charset=utf-8\r\n\r\n").encode()
             + json.dumps(payload, ensure_ascii=False).encode() + b"\r\n"]
    for i, (name, data, ctype) in enumerate(files):
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="files[{i}]"; '
                      f'filename="{name}"\r\nContent-Type: {ctype}\r\n\r\n').encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def deliver(report: dict, att=None, images=()) -> dict:
    """Envoie la remontee sur le salon. Meme retour que reports.deliver :
    {"status": "sent" | "retry" | "rejected", "message", ...}."""
    reference = f"R-{uuid.uuid4().hex[:6].upper()}"
    files = []
    if report.get("log_excerpt"):
        files.append(("extrait-journal.txt", report["log_excerpt"].encode("utf-8"), "text/plain"))
    if att:
        files.append(att)
    files.extend(images)
    body, ctype = _multipart(build_message(report, reference), files)
    try:
        res = site_api.request("POST", webhook_url() + "?wait=true", body=body, content_type=ctype)
    except OSError as exc:
        return {"status": "retry", "message": "Hors ligne : le rapport partira dès que possible.", "detail": str(exc)}
    if res.status in (200, 204):
        return {"status": "sent", "reference": reference, "message": f"Merci, référence {reference}"}
    if res.status == 429:
        try:
            wait = max(1, int(float(res.body.get("retry_after") or res.headers.get("retry-after") or 60)) + 1)
        except (TypeError, ValueError):
            wait = 60
        return {"status": "retry", "wait": wait,
                "message": f"Trop d'envois pour l'instant : nouvel essai dans {max(1, wait // 60)} min."}
    if res.status in (401, 403, 404) or res.status >= 500:
        # Webhook supprime ou Discord en panne : on garde le rapport pour plus tard.
        log.warning("Webhook Discord : HTTP %s", res.status)
        return {"status": "retry", "wait": 3600, "message": "Le salon de la bêta ne répond pas : le rapport partira plus tard."}
    log.warning("Discord a refuse la remontee : HTTP %s %s", res.status, res.body)
    return {"status": "rejected", "error": str(res.status),
            "message": f"Le rapport a été refusé ({res.body.get('message') or res.status})."}
