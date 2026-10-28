"""Echanges avec le site Lincea (contrat : docs/api-app.md du depot Lincea).

- base_url() : https://lincea.app, ou LINCEA_BASE_URL pour tester en local
  (http://localhost:3001) ;
- device_headers() : en-tetes X-Lincea-* envoyes a chaque appel au site ;
- request() : appel HTTP qui renvoie TOUJOURS une Response (meme 4xx/5xx),
  ou leve OSError si le site est injoignable (hors ligne, DNS, delai).

Stdlib uniquement : importe tres tot (capteur de plantages), il ne doit
tirer aucune dependance lourde.
"""
import json
import os
import platform
import socket
import ssl
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .version import APP_VERSION

DEFAULT_BASE_URL = "https://lincea.app"
CACHE_DIR = Path.home() / ".rallye_classifier"
DEVICE_FILE = CACHE_DIR / "device_id"
TIMEOUT = 15

_device_id = None


def base_url() -> str:
    return os.environ.get("LINCEA_BASE_URL", DEFAULT_BASE_URL).rstrip("/")


def url(path: str) -> str:
    return base_url() + "/" + path.lstrip("/")


# ── Identite du poste ────────────────────────────────────────────────────────
def device_id() -> str:
    """UUID genere une fois et garde sur la machine (compte des postes)."""
    global _device_id
    if _device_id:
        return _device_id
    try:
        value = DEVICE_FILE.read_text(encoding="utf-8").strip()
        uuid.UUID(value)
    except (OSError, ValueError):
        value = str(uuid.uuid4())
        try:
            DEVICE_FILE.parent.mkdir(parents=True, exist_ok=True)
            DEVICE_FILE.write_text(value, encoding="utf-8")
        except OSError:
            pass   # dossier en lecture seule : identifiant stable le temps de la session
    _device_id = value
    return value


def device_name() -> str:
    name = socket.gethostname() or platform.node() or ""
    return name.removesuffix(".local")[:120]


def platform_label() -> str:
    """'macOS 15.2 arm64', 'Windows 11 x64'..."""
    machine = platform.machine().lower()
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64"}.get(machine, machine)
    system = platform.system()
    if system == "Darwin":
        name = f"macOS {platform.mac_ver()[0]}"
    elif system == "Windows":
        release = platform.release()
        try:   # Windows 11 se presente encore comme « 10 » : on lit le numero de build
            if release == "10" and int(platform.version().split(".")[2]) >= 22000:
                release = "11"
        except (IndexError, ValueError):
            pass
        name = f"Windows {release}"
    else:
        name = f"{system} {platform.release()}"
    return f"{name} {arch}".strip()[:80]


def device_headers() -> dict:
    # Les en-tetes HTTP sont en latin-1 : un nom de poste accentue est translittere.
    name = device_name().encode("latin-1", "replace").decode("latin-1")
    return {
        "X-Lincea-Device-Id": device_id(),
        "X-Lincea-Device-Name": name,
        "X-Lincea-Platform": platform_label(),
        "X-Lincea-App-Version": APP_VERSION,
    }


def user_agent() -> str:
    return f"Lincea-Desktop/{APP_VERSION} ({platform_label()}; +https://lincea.app)"


# ── HTTP ─────────────────────────────────────────────────────────────────────
@dataclass
class Response:
    status: int
    body: dict = field(default_factory=dict)
    headers: dict = field(default_factory=dict)

    @property
    def error(self) -> str:
        return str(self.body.get("error") or "")

    def retry_after(self, default: int = 3600) -> int:
        for value in (self.headers.get("retry-after"), self.body.get("retry_after")):
            try:
                return max(1, int(value))
            except (TypeError, ValueError):
                continue
        return default


def request(method: str, path_or_url: str, *, token: str = "", body: bytes = None,
            content_type: str = "", headers: dict = None, timeout: float = TIMEOUT) -> Response:
    target = path_or_url if "://" in path_or_url else url(path_or_url)
    # User-Agent explicite : Cloudflare (devant Discord, et souvent devant les
    # sites) refuse celui de Python par defaut (403, « error code: 1010 »).
    h = {"User-Agent": user_agent(), **device_headers(), "Accept": "application/json", **(headers or {})}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if content_type:
        h["Content-Type"] = content_type
    req = urllib.request.Request(target, data=body, method=method, headers=h)
    ctx = ssl.create_default_context() if target.startswith("https://") else None
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return Response(r.status, _json(r.read()), _lower(r.headers))
    except urllib.error.HTTPError as e:
        try:
            raw = e.read()
        except OSError:
            raw = b""
        return Response(e.code, _json(raw), _lower(e.headers))
    # urllib.error.URLError, TimeoutError, ConnectionError... sont des OSError :
    # l'appelant les traite comme « hors ligne ».


def _json(raw: bytes) -> dict:
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
        return data if isinstance(data, dict) else {}
    except (UnicodeDecodeError, ValueError):
        return {}


def _lower(headers) -> dict:
    return {k.lower(): v for k, v in (headers or {}).items()}
