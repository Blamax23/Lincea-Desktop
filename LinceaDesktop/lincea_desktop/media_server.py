"""Serveur local des medias pour la page Verifier : l'interface (servie par
pywebview) ne peut pas lire directement les fichiers du disque.

- 127.0.0.1 uniquement, port choisi par le systeme, jeton aleatoire dans
  chaque adresse : une autre page ou un autre programme ne peut rien lire ;
- uniquement les fichiers SOUS les dossiers ouverts (Verifier "v", Monter "m") ;
- requetes partielles (Range) : indispensables pour avancer dans une video ;
- /t/ : vignette JPEG reduite (photos de 24 Mpx, image d'une video sans crop),
  mise en cache dans ~/.rallye_classifier/vignettes. Sans OpenCV : sous
  Windows, cv2 ne sait ni lire ni ecrire un chemin accentue (« Vidéos »,
  C:\\Users\\Rémi) ; Pillow et ffmpeg, si ;
- fichiers ouverts en partage complet (winsupport.open_shared) : Verifier peut
  ranger la video pendant que le lecteur la charge, meme sous Windows.
"""
import hashlib
import subprocess
import mimetypes
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from fftools import FFMPEG
from log_setup import get_logger
from rallye_common import PHOTO_EXTENSIONS, VIDEO_EXTENSIONS

from .winsupport import open_shared

log = get_logger("desktop")

CHUNK = 256 * 1024
THUMB_DIR = Path.home() / ".rallye_classifier" / "vignettes"
THUMB_SIZE = 480


def _content_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in (".mp4", ".m4v"):
        return "video/mp4"
    if ext == ".mov":
        return "video/quicktime"
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def make_thumbnail(path: Path, size: int = THUMB_SIZE):
    """Chemin d'une vignette JPEG en cache (cree si besoin), ou None."""
    try:
        st = path.stat()
    except OSError:
        return None
    key = hashlib.sha1(f"{path}|{st.st_mtime_ns}|{st.st_size}|{size}".encode()).hexdigest()
    out = THUMB_DIR / f"{key}.jpg"
    if out.is_file():
        return out
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower()
    try:
        if ext in PHOTO_EXTENSIONS:
            from PIL import Image, ImageOps
            img = Image.open(path)
            img.draft("RGB", (size * 2, size * 2))   # decode JPEG directement en petit
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((size, size))
            img.save(out, "JPEG", quality=82)
            return out
        if ext in VIDEO_EXTENSIONS:
            from .montage_engine import probe
            at = (probe(path).get("duration") or 0) * 0.4
            res = subprocess.run(
                [FFMPEG, "-v", "error", "-nostdin", "-y", "-ss", f"{at:.2f}", "-i", str(path),
                 "-frames:v", "1", "-vf", f"scale={size}:{size}:force_original_aspect_ratio=decrease",
                 "-q:v", "4", str(out)], capture_output=True, timeout=60)
            return out if res.returncode == 0 and out.is_file() else None
    except Exception:
        log.exception("Vignette impossible pour %s", path)
    return None


class MediaServer:
    def __init__(self):
        self.token = secrets.token_urlsafe(16)
        self.roots = {}   # nom court -> Path : seuls dossiers servis
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass   # pas de journal par requete (des centaines par page)

            def do_GET(self):
                server._handle(self, head=False)

            def do_HEAD(self):
                server._handle(self, head=True)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def close(self):
        self._httpd.shutdown()

    # ── Adresses ──────────────────────────────────────────────────────────
    def url(self, rel: str, thumb=False, root="v") -> str:
        kind = "t" if thumb else "f"
        return f"http://127.0.0.1:{self.port}/{self.token}/{kind}/{root}/{quote(rel)}"

    def _resolve(self, name: str, rel: str):
        if name not in self.roots:
            return None
        root = Path(self.roots[name]).resolve()
        path = (root / rel).resolve()
        if path != root and root not in path.parents:
            return None   # ../ : hors du dossier ouvert
        return path if path.is_file() else None

    # ── Requetes ──────────────────────────────────────────────────────────
    def _handle(self, req, head):
        parts = urlsplit(req.path).path.split("/", 4)   # ["", token, kind, root, rel]
        if len(parts) != 5 or not secrets.compare_digest(parts[1], self.token) \
                or parts[2] not in ("f", "t"):
            return req.send_error(404)
        path = self._resolve(parts[3], unquote(parts[4]))
        if path is None:
            return req.send_error(404)
        if parts[2] == "t":
            path = make_thumbnail(path)
            if path is None:
                return req.send_error(404)
        try:
            self._send_file(req, path, head)
        except ConnectionError:
            pass   # le lecteur video annule souvent ses requetes : normal (Windows : 10053)

    @staticmethod
    def _send_file(req, path: Path, head):
        size = path.stat().st_size
        start, end = 0, size - 1
        rng = req.headers.get("Range")
        partial = False
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].split(",")[0].partition("-")
            try:
                if a:
                    start = int(a)
                    end = int(b) if b else size - 1
                else:                       # "bytes=-500" : les 500 derniers octets
                    start = max(0, size - int(b))
                end = min(end, size - 1)
                partial = start <= end
            except ValueError:
                partial = False
            if not partial:
                req.send_response(416)
                req.send_header("Content-Range", f"bytes */{size}")
                req.end_headers()
                return
        length = end - start + 1
        req.send_response(206 if partial else 200)
        req.send_header("Content-Type", _content_type(path))
        req.send_header("Accept-Ranges", "bytes")
        req.send_header("Content-Length", str(length))
        req.send_header("Cache-Control", "no-store")
        if partial:
            req.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        req.end_headers()
        if head:
            return
        with open_shared(path) as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(CHUNK, left))
                if not chunk:
                    break
                req.wfile.write(chunk)
                left -= len(chunk)
