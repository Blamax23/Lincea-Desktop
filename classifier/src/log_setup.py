"""Logging partage, leger (stdlib uniquement) : safe a importer depuis
n'importe quel module (review_ai.py evite volontairement de charger
YOLO/OCR juste pour ses besoins -> ce module ne doit jamais tirer de
dependance lourde).

Ecrit dans ~/.rallye_classifier/classifier.log (rotatif, 3 x 2 Mo). Ca
donne une trace exploitable quand un client signale un souci, au lieu
d'un "except: pass" qui ne laisse rien.
"""
import logging
import logging.handlers
from pathlib import Path

_LOG_DIR = Path.home() / ".rallye_classifier"
_LOG_FILE = _LOG_DIR / "classifier.log"
LOG_DIR = _LOG_DIR  # aussi utilise pour les mesures de montage
_configured = False


def _setup():
    global _configured
    if _configured:
        return
    _configured = True
    try:
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            _LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
        root = logging.getLogger("rallye")
        root.setLevel(logging.INFO)
        root.addHandler(handler)
    except Exception:
        # Si meme la mise en place du logging echoue (dossier home
        # inaccessible...), on ne doit pas planter l'app pour autant -
        # get_logger() renverra un logger sans handler, silencieux mais
        # inoffensif.
        pass


def get_logger(name: str) -> logging.Logger:
    _setup()
    return logging.getLogger(f"rallye.{name}")
