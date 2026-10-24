"""Remontees vers le site : erreurs, plantages et messages de l'utilisateur.

Contrat : docs/api-app.md (POST /api/app/v1/reports) du depot Lincea.

Regles (RGPD) :
- RIEN ne part sans le consentement explicite de l'utilisateur, donne dans
  l'app (case non cochee par defaut), pour la version CONSENT_VERSION du
  texte ; le retirer vide la file locale et coupe tout envoi ;
- chaque remontee est nettoyee : dossier personnel -> « ~ », adresses e-mail
  masquees ; jamais d'image ni de video des rushes : seules partent les
  captures d'ecran AJOUTEES par l'utilisateur (3 au plus, reduites) et, a sa
  demande, le journal texte de l'app ;
- un plantage est d'abord MONTRE a l'utilisateur (sauf s'il a choisi l'envoi
  automatique) ; le meme plantage ne repart jamais deux fois pour une version.

Ce que voit l'admin du site : `message` = titre (1re ligne) et texte ;
`context` = tableau « libelle -> valeur » (valeurs simples) ; `log_excerpt` =
bloc de texte (pour une erreur : la trace Python complete, PUIS la fin du
journal).

File locale (~/.rallye_classifier/rapports/file) : une remontee non envoyee
(hors ligne, serveur indisponible, trop d'envois) y attend un nouvel essai.

Stdlib a l'import (installe des le lancement pour capter les plantages) ;
Pillow n'est charge que pour traiter une capture d'ecran.
"""
import base64
import gzip
import hashlib
import io
import json
import re
import sys
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

from log_setup import LOG_DIR, get_logger

from . import site_api
from .version import APP_VERSION

log = get_logger("desktop")

CONSENT_VERSION = "2026-10"
PRIVACY_PATH = "fr/legal/privacy"
ENDPOINT = "/api/app/v1/reports"
KINDS = ("error", "crash", "feedback")

REPORTS_DIR = LOG_DIR / "rapports"
LOG_FILE = LOG_DIR / "classifier.log"

MAX_MESSAGE = 4000
MAX_ERROR_TYPE = 200
MAX_CONTEXT = 16_000
MAX_VALUE = 500                 # une valeur de contexte (texte) au plus
MAX_EXCERPT = 20_000            # le site garde les 20 000 DERNIERS caracteres
MAX_TRACE = 8_000               # part de l'extrait reservee a la trace Python
MAX_ATTACHMENT = 2 * 1024 * 1024
MAX_BODY = 4 * 1024 * 1024      # requete complete (limite de l'hebergeur)
MAX_IMAGES = 3
MAX_IMAGE = int(1.5 * 1024 * 1024)
IMAGE_WIDTH = 1920
IMAGE_QUALITY = 80
THUMB_SIZE = 240
MAX_QUEUE = 50
QUEUE_MAX_AGE = 30 * 86400      # au-dela, une remontee jamais partie est abandonnee
BACKOFF_MAX = 6 * 3600

# Phrase « ce que faisait l'utilisateur », d'apres context["step"].
ACTIVITY = {
    "tri": "Pendant un tri",
    "review": "Pendant la review IA",
    "montage": "Pendant un montage",
    "interface": "Dans l'interface de l'app",
}

_lock = threading.RLock()
_hooks_installed = False


class CaptureError(ValueError):
    """Capture d'ecran refusee (message affichable tel quel)."""


def _now() -> float:
    return time.time()


def _iso(ts: float = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else _now(), timezone.utc).isoformat()


# ── Reglages : consentement, envoi automatique, plantages deja traites ──────
def _state_file() -> Path:
    return REPORTS_DIR / "reglages.json"


def _queue_dir() -> Path:
    return REPORTS_DIR / "file"


def _captures_dir() -> Path:
    return REPORTS_DIR / "captures"


def _load_state() -> dict:
    try:
        data = json.loads(_state_file().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {"consent": {}, "auto": False, "seen": {}, **data}
    except (OSError, ValueError):
        pass
    return {"consent": {}, "auto": False, "seen": {}}


def _save_state(state: dict) -> None:
    try:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        _state_file().write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        log.exception("Reglages des rapports non enregistres")


def _discord_enabled() -> bool:
    from . import discord_sink   # TEMPORAIRE (beta)
    return discord_sink.enabled()


def consent_given() -> bool:
    c = _load_state().get("consent") or {}
    return bool(c.get("given")) and c.get("version") == CONSENT_VERSION


def set_consent(given: bool) -> dict:
    """Donne ou retire le consentement. Le retirer supprime aussi les
    remontees en attente (jamais envoyees) et coupe l'envoi automatique."""
    with _lock:
        state = _load_state()
        state["consent"] = {"given": bool(given), "version": CONSENT_VERSION, "at": _iso()}
        if not given:
            state["auto"] = False
            for item in _items():
                _remove(item["id"])
        _save_state(state)
    return status()


def set_auto(on: bool) -> dict:
    with _lock:
        state = _load_state()
        state["auto"] = bool(on) and consent_given()
        _save_state(state)
        if state["auto"]:
            for item in _items():
                if not item.get("approved"):
                    item["approved"] = True
                    _write(item)
    return status()


def status() -> dict:
    state = _load_state()
    items = _items()
    return {
        "consent": consent_given(),
        "consent_version": CONSENT_VERSION,
        "auto": bool(state.get("auto")) and consent_given(),
        "queued": sum(1 for i in items if i.get("approved")),
        "pending": [summary(i) for i in items if not i.get("approved")],
        "privacy_path": PRIVACY_PATH,
        "max_images": MAX_IMAGES,
        "beta_discord": _discord_enabled(),   # TEMPORAIRE
    }


# ── Nettoyage ────────────────────────────────────────────────────────────────
_HOME_PATTERNS = [
    re.compile(r"/Users/[^/\s'\"]+"),                     # macOS
    re.compile(r"/home/[^/\s'\"]+"),                      # Linux
    re.compile(r"[A-Za-z]:(\\{1,2}|/)Users(\\{1,2}|/)[^\\/\s'\"]+", re.I),   # Windows (et repr)
]
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


def scrub(text: str) -> str:
    """Retire ce qui identifie l'utilisateur : dossier personnel -> « ~ »,
    adresses e-mail masquees."""
    if not text:
        return text or ""
    text = str(text)
    home = str(Path.home())
    for variant in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
        if len(variant) > 3:
            text = text.replace(variant, "~")
    for pat in _HOME_PATTERNS:
        text = pat.sub("~", text)
    return _EMAIL.sub("<e-mail>", text)


def _simple(value):
    """Valeur de contexte simple (texte, nombre, booleen) et nettoyee ; une
    liste ou un objet devient un court texte JSON."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    return scrub(str(value))[:MAX_VALUE]


def _fit_context(context: dict) -> dict:
    """Contexte a plat, nettoye, sous 16 Ko (les plus grosses valeurs sautent)."""
    ctx = {str(k)[:60]: _simple(v) for k, v in (context or {}).items()
           if v is not None and v != ""}
    while ctx and len(json.dumps(ctx, ensure_ascii=False)) > MAX_CONTEXT:
        ctx.pop(max(ctx, key=lambda k: len(json.dumps(ctx[k], ensure_ascii=False))))
    return ctx


def log_tail(chars: int = MAX_EXCERPT) -> str:
    """Fin du journal de l'app, nettoyee."""
    if chars <= 0:
        return ""
    try:
        with open(LOG_FILE, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - chars * 2))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    # Fins de ligne Windows (\r\n) ramenees a \n : un seul format affiche par le site.
    return scrub(text.replace("\r\n", "\n"))[-chars:]


def excerpt(trace: str = "") -> str:
    """Bloc envoye en log_excerpt : la trace (si erreur) EN TETE, puis la fin
    du journal. Jamais plus de 20 000 caracteres : le site coupe le debut,
    la trace serait perdue."""
    trace = scrub(trace or "").strip()
    if len(trace) > MAX_TRACE:
        trace = trace[:2000] + "\n[…]\n" + trace[-(MAX_TRACE - 2010):]
    if not trace:
        return log_tail()
    head = f"{trace}\n\n── Fin du journal ──\n"
    return head + log_tail(MAX_EXCERPT - len(head))


def _log_attachment():
    """(nom, octets, type) du journal complet nettoye, 2 Mo au plus."""
    try:
        text = scrub(LOG_FILE.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    data = text.encode("utf-8")
    if len(data) <= MAX_ATTACHMENT:
        return "lincea.log", data, "text/plain"
    packed = gzip.compress(data)
    while len(packed) > MAX_ATTACHMENT and len(data) > 1024:   # tres improbable : on garde la fin
        data = data[len(data) // 4:]
        packed = gzip.compress(data)
    return "lincea.log.gz", packed, "application/gzip"


# ── Captures d'ecran ─────────────────────────────────────────────────────────
def normalize_image(raw: bytes):
    """Image quelconque -> (JPEG, largeur, hauteur) : 1920 px de large au plus,
    qualite ~80, 1,5 Mo au plus. Leve CaptureError si ce n'est pas une image."""
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise CaptureError("Ce fichier n'est pas une image lisible.") from exc
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        flat = Image.new("RGB", img.size, (255, 255, 255))
        flat.paste(img, mask=img.getchannel("A"))
        img = flat
    else:
        img = img.convert("RGB")
    if img.width > IMAGE_WIDTH:
        img = img.resize((IMAGE_WIDTH, max(1, round(img.height * IMAGE_WIDTH / img.width))),
                         Image.LANCZOS)
    quality = IMAGE_QUALITY
    while True:
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, optimize=True, progressive=True)
        data = buf.getvalue()
        if len(data) <= MAX_IMAGE:
            return data, img.width, img.height
        if quality > 50:
            quality -= 10
        else:   # encore trop lourde (image tres detaillee) : on la reduit
            img = img.resize((max(1, int(img.width * 0.8)), max(1, int(img.height * 0.8))),
                             Image.LANCZOS)


def _thumb(data: bytes) -> str:
    from PIL import Image
    img = Image.open(io.BytesIO(data))
    img.thumbnail((THUMB_SIZE, THUMB_SIZE))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=75)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _capture_info(path: Path) -> dict:
    from PIL import Image
    data = path.read_bytes()
    with Image.open(io.BytesIO(data)) as img:
        w, h = img.size
    return {"id": path.stem, "name": f"capture-{path.stem[:6]}.jpg", "size": len(data),
            "width": w, "height": h, "thumb": _thumb(data)}


def captures() -> list:
    """Captures en cours d'ajout au formulaire (dans l'ordre d'ajout)."""
    try:
        files = sorted(_captures_dir().glob("*.jpg"), key=lambda p: p.stat().st_mtime_ns)
    except OSError:
        return []
    return [_capture_info(p) for p in files]


def add_capture(raw: bytes) -> dict:
    """Ajoute une capture (collee, glissee ou choisie) au formulaire."""
    with _lock:
        if len(list(_captures_dir().glob("*.jpg"))) >= MAX_IMAGES:
            raise CaptureError(f"{MAX_IMAGES} captures au plus : retires-en une d'abord.")
        data, _w, _h = normalize_image(raw)
        _captures_dir().mkdir(parents=True, exist_ok=True)
        path = _captures_dir() / f"{uuid.uuid4().hex}.jpg"
        path.write_bytes(data)
        return _capture_info(path)


def remove_capture(capture_id: str) -> None:
    if re.fullmatch(r"[0-9a-f]{32}", capture_id or ""):
        (_captures_dir() / f"{capture_id}.jpg").unlink(missing_ok=True)


def clear_captures() -> None:
    for p in _captures_dir().glob("*.jpg"):
        p.unlink(missing_ok=True)


def _capture_files(ids) -> list:
    """(nom, octets, type) des captures demandees, dans l'ordre."""
    out = []
    for cid in list(ids or [])[:MAX_IMAGES]:
        if not re.fullmatch(r"[0-9a-f]{32}", str(cid)):
            continue
        p = _captures_dir() / f"{cid}.jpg"
        if p.is_file():
            out.append((f"capture-{len(out) + 1}.jpg", p.read_bytes(), "image/jpeg"))
    return out


# ── Construction ─────────────────────────────────────────────────────────────
def build(kind: str, message: str, error_type: str = None, context: dict = None,
          with_excerpt: bool = True, trace: str = "") -> dict:
    """Remontee prete a l'envoi (sans le consentement, ajoute a l'envoi)."""
    if kind not in KINDS:
        raise ValueError(f"kind inconnu : {kind}")
    message = scrub(message).strip()[:MAX_MESSAGE] or "(sans message)"
    payload = {
        "kind": kind,
        "message": message,
        "app_version": APP_VERSION,
        "platform": site_api.platform_label(),
        "context": _fit_context(context),
    }
    if error_type:
        payload["error_type"] = scrub(error_type)[:MAX_ERROR_TYPE]
    if with_excerpt or trace:
        text = excerpt(trace)
        if text:
            payload["log_excerpt"] = text
    return payload


def error_message(exc: BaseException, context: dict = None) -> str:
    """« KeyError: 'number' » puis, si on le sait, ce que faisait l'utilisateur."""
    text = " ".join(str(exc).split())
    first = f"{type(exc).__name__}: {text}" if text else f"{type(exc).__name__} (sans message)"
    ctx = context or {}
    activity = ACTIVITY.get(ctx.get("step"))
    if not activity:
        return first
    what = []
    if ctx.get("mode") in ("video", "photo") and ctx.get("step") == "tri":
        activity += " des vidéos" if ctx["mode"] == "video" else " des photos"
    if ctx.get("file"):
        what.append(f"sur le fichier {ctx['file']}")
    count = ctx.get("videos") if ctx.get("videos") is not None else ctx.get("photos")
    if isinstance(count, int):
        what.append(f"({count} fichier{'s' if count > 1 else ''})")
    return f"{first}\n{' '.join([activity] + what)}."


def fingerprint(kind: str, error_type: str, message: str, where: str = "") -> str:
    """Meme probleme = meme empreinte, d'un lancement a l'autre (chemins,
    nombres et identifiants retires, comme le regroupement du site)."""
    first = (message or "").split("\n")[0]
    norm = re.sub(r"([A-Za-z]:)?[\\/][^\s'\"]+", "<chemin>", first)
    norm = re.sub(r"0x[0-9a-f]+", "<hex>", norm, flags=re.I)
    norm = re.sub(r"\b[0-9a-f]{8,}\b", "<id>", norm, flags=re.I)
    norm = re.sub(r"\d+", "<n>", norm)
    norm = re.sub(r"\s+", " ", norm).strip().lower()[:300]
    return hashlib.sha256(f"{kind}|{error_type or ''}|{norm}|{where}".encode()).hexdigest()[:24]


def _report_body(payload: dict) -> dict:
    return {**payload, "consent": {"given": True, "version": CONSENT_VERSION}}


def _encode(report: dict, att=None, images=()):
    """(corps, type) : JSON seul, ou multipart des qu'il y a un fichier."""
    if not att and not images:
        return json.dumps(report, ensure_ascii=False).encode(), "application/json"
    boundary = f"----lincea{uuid.uuid4().hex}"
    parts = [
        # Sans filename : le site lit « report » comme un champ texte (JSON).
        (f'--{boundary}\r\nContent-Disposition: form-data; name="report"\r\n'
         f"Content-Type: application/json; charset=utf-8\r\n\r\n").encode()
        + json.dumps(report, ensure_ascii=False).encode() + b"\r\n"]
    for field, (name, data, ctype) in ([("log", att)] if att else []) + [("images", i) for i in images]:
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
                      f'filename="{name}"\r\nContent-Type: {ctype}\r\n\r\n').encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _too_big_message(size: int) -> str:
    return (f"L'envoi ferait {size / 1048576:.1f} Mo, au-delà des {MAX_BODY // 1048576} Mo "
            "acceptés : retire une capture ou décoche le journal.")


def preview(payload: dict, attach_log: bool = False, capture_ids=()) -> dict:
    """Ce qui partira exactement, pour le montrer avant validation."""
    att = _log_attachment() if attach_log else None
    images = _capture_files(capture_ids)
    size = len(_encode(_report_body(payload), att, images)[0])
    by_id = {c["id"]: c for c in captures()}
    shots = [by_id[c] for c in capture_ids if c in by_id][:MAX_IMAGES]
    return {"json": json.dumps(_report_body(payload), ensure_ascii=False, indent=2),
            "attachment": {"name": att[0], "size": len(att[1])} if att else None,
            "images": [{"name": f"capture-{i + 1}.jpg", "size": c["size"], "width": c["width"],
                        "height": c["height"], "thumb": c["thumb"]} for i, c in enumerate(shots)],
            "total": size, "too_big": size > MAX_BODY,
            "too_big_message": _too_big_message(size) if size > MAX_BODY else ""}


# ── File locale ──────────────────────────────────────────────────────────────
def _items() -> list:
    out = []
    try:
        files = sorted(_queue_dir().glob("*.json"))
    except OSError:
        return out
    for f in files:
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            f.unlink(missing_ok=True)
    return sorted(out, key=lambda i: i.get("created", 0))


def _write(item: dict) -> None:
    _queue_dir().mkdir(parents=True, exist_ok=True)
    tmp = _queue_dir() / f"{item['id']}.tmp"
    tmp.write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_queue_dir() / f"{item['id']}.json")


def _remove(item_id: str) -> None:
    for f in _queue_dir().glob(f"{item_id}.*"):
        f.unlink(missing_ok=True)


def _get(item_id: str):
    return next((i for i in _items() if i["id"] == item_id), None)


def summary(item: dict) -> dict:
    p = item["payload"]
    return {"id": item["id"], "kind": p["kind"], "title": p["message"].split("\n")[0][:200],
            "message": p["message"], "occurrences": item.get("occurrences", 1),
            "created": _iso(item.get("created")), "preview": preview(p)["json"],
            "attach_log": bool(item.get("attachment"))}


def enqueue(payload: dict, approved: bool, fp: str = None, attach_log: bool = False,
            images=()):
    """Ajoute une remontee a la file. Renvoie l'element, ou None si ce
    probleme a deja ete envoye (ou refuse) pour cette version de l'app.
    `images` : (nom, octets, type) des captures, copiees dans la file."""
    with _lock:
        state = _load_state()
        if fp:
            seen = state["seen"].get(fp)
            if seen and seen.get("version") == APP_VERSION:
                return None
            for item in _items():
                if item.get("fingerprint") == fp:
                    item["occurrences"] = item.get("occurrences", 1) + 1
                    _write(item)
                    return item
        item = {"id": uuid.uuid4().hex, "created": _now(), "payload": payload,
                "approved": bool(approved), "fingerprint": fp, "occurrences": 1,
                "attempts": 0, "next_try": 0, "attachment": None, "images": []}
        _queue_dir().mkdir(parents=True, exist_ok=True)
        if attach_log:
            att = _log_attachment()
            if att:
                (_queue_dir() / f"{item['id']}.att").write_bytes(att[1])
                item["attachment"] = {"name": att[0], "type": att[2]}
        for n, (name, data, ctype) in enumerate(images[:MAX_IMAGES], 1):
            (_queue_dir() / f"{item['id']}.img{n}").write_bytes(data)
            item["images"].append({"name": name, "type": ctype, "file": f"{item['id']}.img{n}"})
        _write(item)
        _trim()
        return item


def _trim():
    items = _items()
    cutoff = _now() - QUEUE_MAX_AGE
    for i, item in enumerate(items):
        if i < len(items) - MAX_QUEUE or item.get("created", 0) < cutoff:
            _remove(item["id"])


def _remember(item: dict, outcome: str) -> None:
    if not item.get("fingerprint"):
        return
    state = _load_state()
    state["seen"][item["fingerprint"]] = {"version": APP_VERSION, "outcome": outcome, "at": _iso()}
    if len(state["seen"]) > 500:   # garde les plus recents
        state["seen"] = dict(sorted(state["seen"].items(), key=lambda kv: kv[1]["at"])[-500:])
    _save_state(state)


def decide(item_id: str, send: bool) -> dict:
    """Choix de l'utilisateur pour une remontee montree (plantage...)."""
    with _lock:
        item = _get(item_id)
        if item is None:
            return {"status": "gone"}
        if not send:
            _remember(item, "refuse")
            _remove(item_id)
            return {"status": "dropped"}
        item["approved"] = True
        item["next_try"] = 0
        _write(item)
        return {"status": "approved"}


# ── Envoi ────────────────────────────────────────────────────────────────────
def _post(report: dict, token: str, att, images=()):
    body, ctype = _encode(report, att, images)
    return site_api.request("POST", ENDPOINT, token=token, body=body, content_type=ctype)


def _token(lic) -> str:
    tok = getattr(lic, "token", "") or ""
    return "" if tok == "mock" else tok


_REFUSALS = {
    "consentement_requis": "Le site a refusé le rapport : consentement manquant. "
                           "Vérifie le réglage « Rapports d'erreur ».",
    "poste_manquant": "Le rapport a été refusé (identifiant du poste manquant).",
    "json_invalide": "Le rapport a été refusé (format illisible).",
    "trop_volumineux": f"Le rapport est trop lourd ({MAX_BODY // 1048576} Mo au plus) : "
                       "retire une capture ou décoche le journal.",
    "journal_refuse": "Le journal joint a été refusé (trop gros ou format non géré).",
    "format_non_gere": "Le rapport a été refusé (format non géré).",
}


def _refusal(res) -> str:
    b = res.body
    if res.error == "invalide":
        details = b.get("details") or []
        if details:
            d = details[0]
            return f"Rapport refusé : {d.get('champ', '?')} — {d.get('message', '')}".strip()
    if res.error == "trop_d_images":
        return f"Trop de captures : {b.get('max', MAX_IMAGES)} au plus. Retires-en une."
    if res.error == "image_refusee":
        if res.status == 413:
            mb = (b.get("max_bytes") or MAX_IMAGE) / 1048576
            return f"Une capture est trop lourde ({mb:.1f} Mo au plus par image). Retire-la ou remplace-la."
        kinds = ", ".join(t.split("/")[-1].upper() for t in (b.get("accepted") or [])) or "PNG, JPEG, WebP"
        return f"Une capture est dans un format refusé (acceptés : {kinds})."
    return _REFUSALS.get(res.error, f"Le rapport a été refusé (erreur {res.status}).")


def deliver(payload: dict, lic=None, att=None, refresh=None, images=()) -> dict:
    """Un envoi (avec reprises 401 et sans journal s'il est refuse). Ne
    touche pas a la file. Renvoie {"status": "sent"|"retry"|"rejected", ...}.
    Leve PermissionError sans consentement (rien ne part)."""
    if not consent_given():
        raise PermissionError("consentement")
    report = _report_body(payload)
    size = len(_encode(report, att, images)[0])
    if size > MAX_BODY and att:
        att = None          # le journal est facultatif : on le laisse pour passer
        size = len(_encode(report, None, images)[0])
    if size > MAX_BODY:
        return {"status": "rejected", "error": "trop_volumineux", "message": _too_big_message(size)}
    from . import discord_sink   # TEMPORAIRE (beta) : salon Discord tant que le site n'est pas en ligne
    if discord_sink.enabled():
        return discord_sink.deliver(report, att, images)
    token = _token(lic)
    try:
        res = _post(report, token, att, images)
        if res.status == 401 and token:
            token = (refresh(lic) if refresh else "") or ""
            res = _post(report, token, att, images) if token else res
            if res.status == 401:
                token = ""   # sans jeton : accepte, mais rattache a aucun compte
                res = _post(report, token, att, images)
        if att and (res.error == "journal_refuse" or (res.status == 413 and res.error == "trop_volumineux")):
            att = None   # le journal joint est en cause : on envoie sans
            res = _post(report, token, None, images)
    except OSError as exc:
        return {"status": "retry", "message": "Hors ligne : le rapport partira dès que possible.",
                "detail": str(exc)}
    if res.status == 202:
        return {"status": "sent", "reference": res.body.get("reference") or "",
                "message": f"Merci, référence {res.body.get('reference') or '—'}"}
    if res.status == 429:
        wait = res.retry_after()
        return {"status": "retry", "wait": wait,
                "message": f"Trop d'envois pour l'instant : nouvel essai dans {max(1, wait // 60)} min."}
    if res.status >= 500 or res.status in (401, 408):
        return {"status": "retry", "message": "Le site ne répond pas : le rapport partira plus tard."}
    if res.status == 404 or not res.body:
        # Pas l'API Lincea (domaine pas encore branche, page « parquee », proxy) :
        # surtout ne pas jeter le rapport, il partira quand le site sera en ligne.
        return {"status": "retry", "wait": 6 * 3600, "message": "Le site Lincea n'est pas encore en ligne : le rapport partira plus tard."}
    return {"status": "rejected", "error": res.error, "message": _refusal(res)}


def _item_files(item: dict):
    att, images = None, []
    if item.get("attachment"):
        try:
            data = (_queue_dir() / f"{item['id']}.att").read_bytes()
            att = (item["attachment"]["name"], data, item["attachment"]["type"])
        except OSError:
            att = None
    for img in item.get("images") or []:
        try:
            images.append((img["name"], (_queue_dir() / img["file"]).read_bytes(), img["type"]))
        except OSError:
            continue
    return att, images


def _send_item(item: dict, lic, refresh) -> dict:
    att, images = _item_files(item)
    payload = item["payload"]
    if item.get("occurrences", 1) > 1:
        payload = {**payload, "context": {**payload.get("context", {}),
                                          "occurrences": item["occurrences"]}}
    result = deliver(payload, lic, att, refresh, images)
    if result["status"] == "retry":
        item["attempts"] = item.get("attempts", 0) + 1
        delay = result.get("wait") or min(BACKOFF_MAX, 60 * 2 ** item["attempts"])
        item["next_try"] = _now() + delay
        item["last_error"] = result["message"]
        _write(item)
    else:
        _remember(item, "envoye" if result["status"] == "sent" else "refuse_site")
        _remove(item["id"])
    return result


def send_now(item_id: str, lic=None, refresh=None) -> dict:
    with _lock:
        item = _get(item_id)
        if item is None:
            return {"status": "gone", "message": "Ce rapport n'existe plus."}
        if not consent_given():
            return {"status": "rejected", "message": "Donne ton accord pour envoyer des rapports."}
        return _send_item(item, lic, refresh)


def submit(kind: str, message: str, context: dict = None, attach_log: bool = False,
           lic=None, refresh=None, capture_ids=()) -> dict:
    """Message ecrit par l'utilisateur (« Signaler un probleme »), avec ses
    captures : mis en file puis envoye tout de suite si possible."""
    if not consent_given():
        return {"status": "rejected", "message": "Donne ton accord pour envoyer des rapports."}
    if not (message or "").strip():
        return {"status": "rejected", "message": "Décris le problème en quelques mots."}
    payload = build(kind, message, context=context)
    images = _capture_files(capture_ids)
    size = len(_encode(_report_body(payload), _log_attachment() if attach_log else None, images)[0])
    if size > MAX_BODY:
        return {"status": "rejected", "error": "trop_volumineux", "message": _too_big_message(size)}
    item = enqueue(payload, approved=True, attach_log=attach_log, images=images)
    return send_now(item["id"], lic, refresh)


def flush(lic=None, refresh=None) -> list:
    """Envoie les remontees approuvees dont l'heure est venue."""
    if not consent_given():
        return []
    results = []
    with _lock:
        for item in _items():
            if item.get("approved") and item.get("next_try", 0) <= _now():
                r = _send_item(item, lic, refresh)
                results.append(r)
                if r["status"] == "retry" and "wait" in r:   # 429 : inutile d'insister
                    break
    return results


# ── Plantages ────────────────────────────────────────────────────────────────
def _where(tb) -> str:
    frames = traceback.extract_tb(tb) if tb else []
    if not frames:
        return ""
    f = frames[-1]
    return f"{Path(f.filename).name}:{f.name}"


def capture(exc: BaseException, kind: str = "crash", context: dict = None,
            where_hint: str = "", trace: str = "") -> None:
    """Met une exception en file (montree a l'utilisateur, ou envoyee seule
    s'il a choisi l'envoi automatique). `message` = « Type: texte » + ce que
    faisait l'utilisateur ; la trace complete part EN TETE de log_excerpt.
    Ne leve jamais."""
    try:
        etype = type(exc).__name__
        trace = trace or "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        where = _where(exc.__traceback__) or where_hint
        ctx = {**(context or {}), "where": where}
        payload = build(kind, error_message(exc, ctx), error_type=etype, context=ctx, trace=trace)
        auto = consent_given() and bool(_load_state().get("auto"))
        enqueue(payload, approved=auto, fp=fingerprint(kind, etype, f"{etype}: {exc}", where))
    except Exception:
        try:
            log.exception("Plantage non enregistre pour remontee")
        except Exception:
            pass


def install_hooks() -> None:
    """Capte les exceptions non gerees du thread principal et des autres
    threads (traitements). L'ancien comportement (affichage, journal) reste."""
    global _hooks_installed
    if _hooks_installed:
        return
    _hooks_installed = True
    prev_sys, prev_thread = sys.excepthook, threading.excepthook

    def sys_hook(etype, exc, tb):
        if not issubclass(etype, KeyboardInterrupt):
            log.error("Plantage", exc_info=(etype, exc, tb))
            capture(exc if exc is not None else etype(), context={"thread": "principal"})
        prev_sys(etype, exc, tb)

    def thread_hook(args):
        if args.exc_type is not SystemExit and args.exc_value is not None:
            log.error("Plantage dans le thread %s", getattr(args.thread, "name", "?"),
                      exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
            capture(args.exc_value, context={"thread": getattr(args.thread, "name", "?")})
        prev_thread(args)

    sys.excepthook = sys_hook
    threading.excepthook = thread_hook
