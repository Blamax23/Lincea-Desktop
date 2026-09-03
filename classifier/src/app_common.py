"""Utilitaires partages par les pages de l'UI : chemins/config, .env local,
formatage de duree, detection machine (GPU/CPU), stats de calibration,
anti-veille pendant un traitement long, miniatures video.
"""
import os
import sys
import json
import subprocess
from pathlib import Path

import customtkinter as ctk

from log_setup import get_logger

log = get_logger("app_common")

if getattr(sys, "frozen", False):
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
else:
    RESOURCE_DIR = Path(__file__).resolve().parent
MODELS_DIR = RESOURCE_DIR / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR = Path.home() / ".rallye_classifier"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
ENV_FILE = CACHE_DIR / ".env"


def load_dotenv():
    """Charge les variables d'un fichier .env (clé API Gemini, etc.) dans l'env."""
    for envpath in (ENV_FILE, RESOURCE_DIR / ".env"):
        try:
            if not envpath.is_file():
                continue
            for line in envpath.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
        except Exception:
            log.exception("Echec lecture %s - variables (cle Gemini...) non chargees", envpath)


def write_env_value(key: str, value: str):
    """Écrit/maj une variable dans ~/.rallye_classifier/.env (conserve le reste)."""
    lines = []
    try:
        if ENV_FILE.is_file():
            lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    except Exception:
        # Ne PAS ecraser silencieusement un .env existant qu'on n'a pas pu
        # relire : on annule l'ecriture plutot que de repartir d'un fichier
        # vide (qui perdrait tout le contenu deja present).
        log.exception("Echec lecture %s avant reecriture - ecriture de '%s' annulee "
                      "pour ne pas perdre le contenu existant", ENV_FILE, key)
        return
    out, found = [], False
    for ln in lines:
        if ln.strip().startswith(f"{key}="):
            out.append(f"{key}={value}")
            found = True
        else:
            out.append(ln)
    if not found:
        out.append(f"{key}={value}")
    try:
        ENV_FILE.write_text("\n".join(out) + "\n", encoding="utf-8")
    except Exception:
        log.exception("Echec ecriture %s - '%s' non sauvegarde", ENV_FILE, key)


load_dotenv()  # charge la clé Gemini au démarrage (plus besoin de la passer en cmd)


def fmt_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def human_duration(seconds: float) -> str:
    """Durée lisible : '42 s', '3 min 37 s', '1 h 05 min'."""
    seconds = int(max(0, round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} h {m:02d} min"
    if m:
        return f"{m} min {s:02d} s"
    return f"{s} s"


# Préréglages : seuls les leviers "puissance machine" changent (résolution + crops lus).
PRESETS = {
    "Rapide":    {"yolo_imgsz": "512", "top_k_candidates": "16"},
    "Équilibré": {"yolo_imgsz": "960", "top_k_candidates": "30"},
    "Précis":    {"yolo_imgsz": "1280", "top_k_candidates": "40"},
}


def detect_machine() -> dict:
    """Détecte GPU / cœurs / RAM et recommande un préréglage qualité-temps."""
    import os
    cores = os.cpu_count() or 4
    ram_gb = 0
    try:
        ram_gb = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 ** 3))
    except Exception:
        pass
    gpu = "cpu"
    try:
        import torch
        if torch.cuda.is_available():
            gpu = "cuda"
        elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            gpu = "mps"
    except Exception:
        gpu = "inconnu"

    if gpu == "cuda":
        preset, why = "Précis", "GPU NVIDIA détecté"
    elif gpu == "mps":
        preset, why = "Équilibré", "GPU Apple MPS détecté"
    elif gpu == "cpu":
        preset, why = ("Équilibré", f"CPU {cores} cœurs") if cores >= 12 \
            else ("Rapide", f"CPU {cores} cœurs sans GPU")
    else:
        preset, why = "Rapide", "config indéterminée"
    return {"cores": cores, "ram_gb": ram_gb, "gpu": gpu, "preset": preset, "why": why}


# Memoire des temps reels par config (gpu|ocr|imgsz) -> auto-calibration de l'estimation.
TIMING_FILE = CACHE_DIR / "timing_stats.json"

# Heuristique de repli (s/vidéo) tant qu'aucun run reel n'a calibre la config.
# OCR Server est desormais le seul mode propose ; le dict reste pour la
# lisibilite du calcul plutot qu'un facteur en dur.
_BASE_SEC = {"cuda": 1.5, "mps": 4.0, "cpu": 9.0}
_OCR_FACTOR = {"server": 3.0}


def load_timing_stats() -> dict:
    try:
        return json.loads(TIMING_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_timing_stats(stats: dict) -> None:
    try:
        TIMING_FILE.write_text(json.dumps(stats), encoding="utf-8")
    except Exception:
        pass


class KeepAwake:
    """Empêche la mise en veille de l'ordinateur pendant un traitement long.

    macOS  : lance `caffeinate` (veille inactivité/système/disque bloquée).
    Windows: SetThreadExecutionState (système + écran maintenus actifs).
    Linux  : best-effort (systemd-inhibit) sinon sans effet.

    Limite macOS : fermer le CAPOT met quand même en veille. Garder l'écran
    ouvert (l'inactivité, elle, est bien empêchée).
    """
    def __init__(self):
        self._proc = None
        self._win_active = False

    def start(self):
        try:
            if sys.platform == "darwin":
                self._proc = subprocess.Popen(
                    ["caffeinate", "-i", "-m", "-s"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif sys.platform.startswith("win"):
                import ctypes
                # ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
                ctypes.windll.kernel32.SetThreadExecutionState(
                    0x80000000 | 0x00000001 | 0x00000002)
                self._win_active = True
            elif sys.platform.startswith("linux"):
                self._proc = subprocess.Popen(
                    ["systemd-inhibit", "--what=idle:sleep", "--why=Tri vidéo rallye",
                     "sleep", "86400"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            self._proc = None  # outil absent -> on ne bloque pas le traitement

    def stop(self):
        try:
            if self._proc is not None:
                self._proc.terminate()
                self._proc = None
            if self._win_active:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)  # ES_CONTINUOUS
                self._win_active = False
        except Exception:
            pass


def make_thumbnail(path: str, t_sec: float, width: int = 300):
    """Retourne une CTkImage de la frame à t_sec, ou None."""
    try:
        import cv2
        from PIL import Image
        cap = cv2.VideoCapture(str(path))
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0, t_sec) * 1000)
        ok, frame = cap.read()
        cap.release()
        if not ok:
            return None
        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        img = Image.fromarray(frame)
        h = int(img.height * (width / img.width))
        return ctk.CTkImage(light_image=img, dark_image=img, size=(width, h))
    except Exception:
        return None
