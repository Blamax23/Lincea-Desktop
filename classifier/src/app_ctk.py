"""Interface desktop (CustomTkinter) du Classificateur Rallye.

Deux pages :
  - "Classer"  : trie les vidéos par numéro (moteur engine.py).
  - "Montage"  : éditeur de montage (réordonner, couper, carte d'intro, export).

Le moteur tourne dans un thread d'arrière-plan ; les événements remontent à
l'UI via une file lue par le mainloop (Tkinter n'est pas thread-safe).
"""
import os
import re
import sys
import time
import json
import queue
import shutil
import threading
import subprocess
from pathlib import Path
from tkinter import filedialog, messagebox, Label

import customtkinter as ctk

import licensing
import ai_models
from engine_router import run_pipeline_for_model
from montage import (build_titled_montage, build_auto_montage,
                     get_video_duration, VIDEO_EXTENSIONS)
from log_setup import get_logger
from edition import LICENSE_REQUIRED

log = get_logger("app_ctk")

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

# ── Charte graphique : rouge mat, agréable en clair ET en sombre ────────────
# Tuples (clair, sombre) — CustomTkinter choisit selon le mode d'apparence.
BRAND_RED = ("#B23A3A", "#C0453F")          # rouge mat principal
BRAND_RED_HOVER = ("#9C2F2F", "#A83E3A")     # survol / états actifs
BRAND_SOFT = ("#F3E7E7", "#2A1E1E")          # fond teinté rouge très léger
MUTED_HOVER = ("gray85", "gray25")


def apply_brand_theme():
    """Applique la charte rouge mat par-dessus le thème de base (clair+sombre)."""
    ctk.set_default_color_theme("dark-blue")
    t = ctk.ThemeManager.theme

    def setc(widget, **kw):
        if widget in t:
            t[widget].update({k: list(v) if isinstance(v, tuple) else v for k, v in kw.items()})

    setc("CTkButton", fg_color=BRAND_RED, hover_color=BRAND_RED_HOVER)
    setc("CTkProgressBar", progress_color=BRAND_RED)
    setc("CTkCheckBox", fg_color=BRAND_RED, hover_color=BRAND_RED_HOVER)
    setc("CTkRadioButton", fg_color=BRAND_RED, hover_color=BRAND_RED_HOVER)
    setc("CTkSwitch", progress_color=BRAND_RED, button_hover_color=BRAND_RED_HOVER)
    setc("CTkOptionMenu", fg_color=BRAND_RED, button_color=BRAND_RED_HOVER,
         button_hover_color=BRAND_RED_HOVER)
    setc("CTkComboBox", button_color=BRAND_RED, button_hover_color=BRAND_RED_HOVER)
    setc("CTkSegmentedButton", selected_color=BRAND_RED, selected_hover_color=BRAND_RED_HOVER)
    setc("CTkSlider", progress_color=BRAND_RED, button_color=BRAND_RED,
         button_hover_color=BRAND_RED_HOVER)


ctk.set_appearance_mode("dark")
apply_brand_theme()

_MONO = "Consolas" if sys.platform.startswith("win") else "Menlo"
F_TITLE = ("Segoe UI", 22, "bold")
F_SECTION = ("Segoe UI", 15, "bold")
F_MONO = (_MONO, 12)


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


# Choix d'OCR proposes (label affiche -> clef interne moteur).
OCR_CHOICES = {
    "OCR Mobile": "mobile",
    "OCR Server": "server",
    "Vision LLM": "vlm",
}
OCR_DEFAULT_LABEL = "OCR Mobile"

# Memoire des temps reels par config (gpu|ocr|imgsz) -> auto-calibration de l'estimation.
TIMING_FILE = CACHE_DIR / "timing_stats.json"

# Heuristique de repli (s/vidéo) tant qu'aucun run reel n'a calibre la config.
_BASE_SEC = {"cuda": 1.5, "mps": 4.0, "cpu": 9.0}
_OCR_FACTOR = {"mobile": 1.0, "server": 3.0, "vlm": 2.5}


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


# ════════════════════════════════════════════════════════════════════════════
class ClassifyPage(ctk.CTkFrame):
    """Page de tri des vidéos."""
    def __init__(self, master):
        super().__init__(master, fg_color="transparent")
        self.event_queue: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self._timer_running = False
        self._t0 = 0.0
        self._keep_awake = KeepAwake()
        self._gpu = "cpu"
        self._run_sig = ""
        self._last_summary = None
        self._last_output_dir = None

        self.grid_columnconfigure(0, weight=0, minsize=560)  # colonne réglages
        self.grid_columnconfigure(1, weight=1)               # colonne exécution / logs
        self.grid_rowconfigure(2, weight=1)

        self.page_title = ctk.CTkLabel(self, text="Classer les vidéos", font=F_TITLE)
        self.page_title.grid(row=0, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 12))

        # Sélecteur de média : bien visible (pas caché dans les réglages), il
        # change radicalement ce qui est pertinent d'afficher en dessous.
        mode_row = ctk.CTkFrame(self, fg_color="transparent")
        mode_row.grid(row=1, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 14))
        self.media_mode = ctk.CTkSegmentedButton(mode_row, values=["🎥 Vidéos", "📷 Photos"],
                                                 command=self._set_media_mode)
        self.media_mode.set("🎥 Vidéos")
        self.media_mode.grid(row=0, column=0)

        # ════════ COLONNE GAUCHE — réglages (défilables) + Démarrer ════════
        left = ctk.CTkFrame(self, fg_color="transparent")
        left.grid(row=2, column=0, sticky="nsew", padx=(0, 12))
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(0, weight=1)

        settings = ctk.CTkScrollableFrame(left)
        settings.grid(row=0, column=0, sticky="nsew")
        settings.grid_columnconfigure(0, weight=1)

        def outline_button(parent, text, command, **kw):
            return ctk.CTkButton(parent, text=text, command=command,
                                 fg_color="transparent", border_width=1,
                                 border_color=("gray70", "gray40"),
                                 text_color=("gray20", "gray85"),
                                 hover_color=MUTED_HOVER, **kw)

        # ── Entrées / sorties + modèle ──
        io = ctk.CTkFrame(settings, fg_color="transparent")
        io.grid(row=0, column=0, sticky="ew")
        io.grid_columnconfigure(1, weight=1)
        self.input_entry = self._path_row(io, 0, "Vidéos en entrée", label_attr="input_label")
        self.output_entry = self._path_row(io, 1, "Dossier de sortie")
        ctk.CTkLabel(io, text="Modèle").grid(row=2, column=0, sticky="w", padx=12, pady=6)
        mrow = ctk.CTkFrame(io, fg_color="transparent")
        mrow.grid(row=2, column=1, columnspan=2, sticky="ew", padx=12, pady=6)
        mrow.grid_columnconfigure(0, weight=1)
        self.model_menu = ctk.CTkOptionMenu(mrow, values=["aucun"],
                                            command=lambda _=None: self._update_estimate())
        self.model_menu.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ctk.CTkButton(mrow, text="↻", width=36,
                      command=self._refresh_models).grid(row=0, column=1)
        self.estimate_label = ctk.CTkLabel(io, text="", text_color="gray",
                                           font=("Segoe UI", 11), anchor="w")
        self.estimate_label.grid(row=3, column=0, columnspan=3, sticky="w", padx=12, pady=(0, 6))

        # ═══ BLOC 1 — Paramètres principaux (toujours visibles) ═══
        b1 = ctk.CTkFrame(settings, fg_color=("gray92", "gray17"))
        b1.grid(row=1, column=0, sticky="ew", pady=(6, 8))
        b1.grid_columnconfigure(3, weight=1)
        ctk.CTkLabel(b1, text="Paramètres principaux", font=F_SECTION).grid(
            row=0, column=0, columnspan=4, sticky="w", padx=12, pady=(8, 6))

        self._fps_label = ctk.CTkLabel(b1, text="Images analysées / seconde")
        self._fps_label.grid(row=1, column=0, sticky="w", padx=(12, 6), pady=4)
        self.target_fps = ctk.CTkEntry(b1, width=70)
        self.target_fps.insert(0, "0")
        self.target_fps.grid(row=1, column=1, sticky="w", pady=4)
        self._fps_hint = ctk.CTkLabel(b1, text="0 = automatique · essaie 12–15 en 50 fps",
                                      text_color="gray", font=("Segoe UI", 11))
        self._fps_hint.grid(row=1, column=2, columnspan=2, sticky="w", padx=(8, 12))

        self.video_output = ctk.BooleanVar(value=True)
        self.move_video = ctk.BooleanVar(value=False)
        self.resume = ctk.BooleanVar(value=True)
        self.video_output_cb = ctk.CTkCheckBox(b1, text="Ranger les vidéos", variable=self.video_output)
        self.video_output_cb.grid(row=2, column=0, columnspan=2, sticky="w", padx=12, pady=4)
        self.move_cb = ctk.CTkCheckBox(b1, text="Déplacer au lieu de copier", variable=self.move_video)
        self.move_cb.grid(row=3, column=0, columnspan=2, sticky="w", padx=12, pady=4)
        ctk.CTkCheckBox(b1, text="Reprendre si interrompu", variable=self.resume).grid(
            row=2, column=2, columnspan=2, sticky="w", padx=4, pady=4)

        # Sous-bloc "Liste des engagés" : separe visuellement du reste (ligne +
        # petit intitule) tout en restant dans le meme compartiment (b1).
        ctk.CTkFrame(b1, height=1, fg_color=("gray75", "gray30")).grid(
            row=4, column=0, columnspan=4, sticky="ew", padx=12, pady=(10, 8))
        ctk.CTkLabel(b1, text="LISTE DES ENGAGÉS", text_color="gray",
                     font=("Segoe UI", 11, "bold")).grid(
            row=5, column=0, columnspan=4, sticky="w", padx=12, pady=(0, 4))

        self.startlist_path = ""
        self.startlist_strict = ctk.BooleanVar(value=False)
        ctk.CTkButton(b1, text="Liste des engagés…", width=150,
                      command=self._pick_startlist).grid(row=6, column=0, columnspan=2,
                                                         sticky="w", padx=12, pady=4)
        self.startlist_label = ctk.CTkLabel(b1, text="Aucune liste", text_color="gray")
        self.startlist_label.grid(row=6, column=2, sticky="w", padx=4, pady=4)
        outline_button(b1, "Retirer", self._clear_startlist, width=70).grid(
            row=6, column=3, sticky="w", pady=4)
        ctk.CTkCheckBox(b1, text="Mode strict",
                        variable=self.startlist_strict).grid(
            row=7, column=0, columnspan=4, sticky="w", padx=12, pady=(0, 12))

        # ═══ BLOC 2 — Paramètres avancés (replié) ═══
        self.adv_btn, self.adv_frame = self._collapsible(settings, "Paramètres avancés")
        self.adv_btn.grid(row=2, column=0, sticky="ew", pady=(0, 2))
        self.adv_frame.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        self.adv_frame.grid_remove()
        ctk.CTkLabel(self.adv_frame, text="Selon la puissance de ta machine.",
                     text_color="gray", font=("Segoe UI", 11)).grid(
            row=0, column=0, columnspan=6, sticky="w", padx=10, pady=(8, 4))

        self.adv_fields = {}
        adv_specs = [
            ("yolo_imgsz", "Résolution YOLO", "960"),
            ("top_k_candidates", "Crops lus / passage", "30"),
            ("yolo_conf", "Confiance YOLO min", "0.20"),
            ("ocr_min_confidence", "Confiance OCR min", "0.20"),
            ("sharpness_min", "Netteté min", "15"),
            ("min_distinct_frames", "Frames mini fiable", "2"),
        ]
        for i, (key, label, default) in enumerate(adv_specs):
            r = 1 + i // 2
            c = (i % 2) * 3
            ctk.CTkLabel(self.adv_frame, text=label).grid(row=r, column=c, sticky="w", padx=(10, 4), pady=4)
            e = ctk.CTkEntry(self.adv_frame, width=70)
            e.insert(0, default)
            e.grid(row=r, column=c + 1, sticky="w", pady=4)
            self.adv_fields[key] = (e, default)

        preset_row = ctk.CTkFrame(self.adv_frame, fg_color="transparent")
        preset_row.grid(row=4, column=0, columnspan=6, sticky="w", padx=10, pady=(10, 2))
        ctk.CTkLabel(preset_row, text="Préréglages :").grid(row=0, column=0, padx=(0, 6))
        for i, (nm, emoji) in enumerate([("Rapide", "⚡"), ("Équilibré", "⚖️"), ("Précis", "🎯")]):
            outline_button(preset_row, f"{emoji} {nm}", lambda n=nm: self._apply_preset(n),
                           width=104).grid(row=0, column=1 + i, padx=3)
        outline_button(preset_row, "🔍 Auto-détection", self._auto_detect, width=140).grid(
            row=0, column=4, padx=(12, 0))
        self.detect_label = ctk.CTkLabel(self.adv_frame, text="", text_color="gray",
                                         font=("Segoe UI", 11))
        self.detect_label.grid(row=5, column=0, columnspan=6, sticky="w", padx=10, pady=(2, 8))

        ctk.CTkLabel(self.adv_frame, text="Optimisations vitesse",
                     font=("Segoe UI", 11, "bold")).grid(
            row=6, column=0, columnspan=6, sticky="w", padx=10, pady=(6, 0))
        self.early_accept = ctk.BooleanVar(value=False)
        self.fast_variants = ctk.BooleanVar(value=False)
        self.enable_detection = ctk.BooleanVar(value=False)  # reconnaissance seule par défaut
        self.debug = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(self.adv_frame, variable=self.early_accept,
                        text="Arrêt anticipé").grid(
            row=7, column=0, columnspan=6, sticky="w", padx=14, pady=2)
        ctk.CTkCheckBox(self.adv_frame, variable=self.fast_variants,
                        text="Variantes OCR réduites").grid(
            row=8, column=0, columnspan=6, sticky="w", padx=14, pady=2)
        ctk.CTkCheckBox(self.adv_frame, variable=self.enable_detection,
                        text="Activer la détection OCR").grid(
            row=9, column=0, columnspan=6, sticky="w", padx=14, pady=2)
        ctk.CTkCheckBox(self.adv_frame, variable=self.debug,
                        text="Mode diagnostic").grid(
            row=10, column=0, columnspan=6, sticky="w", padx=14, pady=(2, 8))

        # ═══ BLOC 3 — Multi-passages (replié) ═══
        self.mp_btn, self.mp_frame = self._collapsible(settings, "Multi-passages")
        self.mp_btn.grid(row=4, column=0, sticky="ew", pady=(0, 2))
        self.mp_frame.grid(row=5, column=0, sticky="ew", pady=(0, 10))
        self.mp_frame.grid_remove()
        self.multi_passage = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(self.mp_frame, text="Activer le multi-passages",
                        variable=self.multi_passage).grid(
            row=0, column=0, columnspan=4, sticky="w", padx=12, pady=(10, 6))
        ctk.CTkLabel(self.mp_frame, text="Écart entre passages · s").grid(
            row=1, column=0, sticky="w", padx=(12, 6), pady=4)
        self.passage_gap = ctk.CTkEntry(self.mp_frame, width=70)
        self.passage_gap.insert(0, "2.0")
        self.passage_gap.grid(row=1, column=1, sticky="w", pady=4)
        ctk.CTkLabel(self.mp_frame, text="Frames mini par passage").grid(
            row=1, column=2, sticky="w", padx=(18, 6), pady=4)
        self.passage_min_frames = ctk.CTkEntry(self.mp_frame, width=70)
        self.passage_min_frames.insert(0, "2")
        self.passage_min_frames.grid(row=1, column=3, sticky="w", pady=4)
        ctk.CTkLabel(self.mp_frame, text="Marge des clips · s").grid(
            row=2, column=0, sticky="w", padx=(12, 6), pady=(4, 12))
        self.video_margin = ctk.CTkEntry(self.mp_frame, width=70)
        self.video_margin.insert(0, "5.0")
        self.video_margin.grid(row=2, column=1, sticky="w", pady=(4, 12))

        # ═══ BLOC 4 — Review IA ═══
        review_block = ctk.CTkFrame(settings, fg_color=("gray92", "gray17"))
        review_block.grid(row=6, column=0, sticky="ew", pady=(0, 4))
        review_block.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(review_block, text="🤖 Review IA",
                     font=F_SECTION).grid(row=0, column=0, columnspan=2, sticky="w",
                                          padx=12, pady=(8, 4))
        self.review_after = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(review_block, text="Lancer la review IA automatiquement après le tri",
                        variable=self.review_after).grid(
            row=1, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 6))
        ctk.CTkLabel(review_block, text="Modèle IA").grid(row=2, column=0, sticky="w", padx=12, pady=(0, 4))
        self.review_model_menu = ctk.CTkOptionMenu(review_block, width=200,
                                                   values=ai_models.names())
        self.review_model_menu.set(ai_models.default_name())
        self.review_model_menu.grid(row=2, column=1, sticky="w", padx=(0, 12), pady=(0, 4))
        self.review_note = ctk.CTkLabel(review_block, text="", text_color="gray",
                                        font=("Segoe UI", 11), anchor="w")
        self.review_note.grid(row=3, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 10))

        # ── Démarrer / Arrêter (sous la colonne réglages, toujours visibles) ──
        runbtns = ctk.CTkFrame(left, fg_color="transparent")
        runbtns.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        runbtns.grid_columnconfigure(0, weight=1)
        self.start_btn = ctk.CTkButton(runbtns, text="Démarrer le tri", height=44,
                                       font=("Segoe UI", 15, "bold"), command=self.start)
        self.start_btn.grid(row=0, column=0, sticky="ew")
        self.stop_btn = ctk.CTkButton(runbtns, text="Arrêter", height=44, width=120,
                                      fg_color="transparent", border_width=1,
                                      border_color=BRAND_RED, text_color=BRAND_RED,
                                      hover_color=MUTED_HOVER, state="disabled", command=self.stop)
        self.stop_btn.grid(row=0, column=1, padx=(8, 0))

        # ════════ COLONNE DROITE — exécution + logs ════════
        right = ctk.CTkFrame(self)
        right.grid(row=2, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(4, weight=1)

        head = ctk.CTkFrame(right, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 4))
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text="Exécution", font=F_SECTION).grid(row=0, column=0, sticky="w")
        self.timer_label = ctk.CTkLabel(head, text="⏱ 00:00", anchor="e", font=(_MONO, 14, "bold"))
        self.timer_label.grid(row=0, column=1, sticky="e")

        self.progress = ctk.CTkProgressBar(right)
        self.progress.set(0)
        self.progress.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 6))
        self.status = ctk.CTkLabel(right, text="Prêt", anchor="w")
        self.status.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 6))

        sec = ctk.CTkFrame(right, fg_color="transparent")
        sec.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 6))
        sec.grid_columnconfigure((0, 1), weight=1)
        outline_button(sec, "📂 Vérifier ce dossier →", self._goto_review).grid(
            row=0, column=0, sticky="ew", padx=(0, 4))
        self.review_btn = outline_button(sec, "🤖 Lancer la review IA", self._run_review_standalone)
        self.review_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        self.log_box = ctk.CTkTextbox(right, font=F_MONO)
        self.log_box.grid(row=4, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.log_box.configure(state="disabled")

        self._refresh_models()
        self._auto_detect()  # pré-règle les paramètres selon la machine au lancement
        self._refresh_review_note()
        self.after(100, self._poll)

    def _collapsible(self, parent, title):
        """Renvoie (bouton, cadre) : cliquer le bouton plie/déplie le cadre."""
        btn = ctk.CTkButton(parent, text=f"▸  {title}", anchor="w", fg_color="transparent",
                            text_color=("gray10", "gray90"), hover_color=MUTED_HOVER)
        frame = ctk.CTkFrame(parent, fg_color=("gray92", "gray17"))
        state = {"open": False}

        def toggle():
            state["open"] = not state["open"]
            if state["open"]:
                frame.grid()
                btn.configure(text=f"▾  {title}")
            else:
                frame.grid_remove()
                btn.configure(text=f"▸  {title}")

        def force_close():
            # Utilisé quand on masque tout le bloc (ex: bascule vers le mode
            # photo) -> repart toujours d'un etat "replie" propre et synchro.
            state["open"] = False
            frame.grid_remove()
            btn.configure(text=f"▸  {title}")

        btn.configure(command=toggle)
        btn.force_close = force_close
        return btn, frame

    def _path_row(self, parent, row, label, label_attr=None):
        lbl = ctk.CTkLabel(parent, text=label)
        lbl.grid(row=row, column=0, sticky="w", padx=12, pady=6)
        if label_attr:
            setattr(self, label_attr, lbl)
        entry = ctk.CTkEntry(parent)
        entry.grid(row=row, column=1, sticky="ew", padx=(0, 6), pady=6)
        ctk.CTkButton(parent, text="…", width=36,
                      command=lambda e=entry: self._browse(e)).grid(row=row, column=2, padx=(0, 12), pady=6)
        return entry

    def _set_media_mode(self, value):
        """Bascule Vidéos <-> Photos : masque les réglages qui n'ont de sens
        que pour des vidéos (multi-passages, cadence d'analyse, rangement)."""
        is_photo = value == "📷 Photos"
        self.page_title.configure(text="Classer les photos" if is_photo else "Classer les vidéos")
        self.input_label.configure(text="Photos en entrée" if is_photo else "Vidéos en entrée")
        self.start_btn.configure(text="Démarrer le tri photo" if is_photo else "Démarrer le tri")

        if is_photo:
            self.mp_btn.force_close()
            self.mp_btn.grid_remove()
            self.mp_frame.grid_remove()
            self._fps_label.grid_remove()
            self.target_fps.grid_remove()
            self._fps_hint.grid_remove()
            self.video_output_cb.grid_remove()
            self.move_cb.grid(row=2, column=0, columnspan=2, sticky="w", padx=12, pady=4)
        else:
            self.mp_btn.grid()
            self._fps_label.grid()
            self.target_fps.grid()
            self._fps_hint.grid()
            self.video_output_cb.grid()
            self.move_cb.grid(row=3, column=0, columnspan=2, sticky="w", padx=12, pady=4)
        self._update_estimate()

    def _browse(self, entry):
        d = filedialog.askdirectory()
        if d:
            entry.delete(0, "end")
            entry.insert(0, d)

    def _has_gemini_key(self) -> bool:
        # La clé IA est fournie par l'abonnement (backend/.env), pas par l'utilisateur.
        return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))

    def _refresh_review_note(self):
        if self._has_gemini_key():
            self.review_note.configure(text="✓ Incluse dans l'abonnement", text_color="#3a8a52")
        else:
            self.review_note.configure(text="Indisponible — aucune clé IA configurée",
                                       text_color="gray")

    def _apply_review_model(self):
        """Applique le modèle IA choisi. La clé est fournie par l'abonnement."""
        os.environ["GEMINI_MODEL"] = ai_models.id_for(self.review_model_menu.get())

    def _goto_review(self):
        """Bascule sur la page Vérifier avec le dossier de sortie déjà renseigné."""
        out = self.output_entry.get().strip()
        if not out:
            self.status.configure(text="Renseigne d'abord un dossier de sortie.")
            return
        app = self.winfo_toplevel()
        if hasattr(app, "show") and hasattr(app, "pages"):
            app.show("review")
            review_page = app.pages.get("review")
            if review_page is not None:
                review_page._load_from_classify()  # lit l'output de Classer et charge

    def _run_review_standalone(self):
        """Lance la review IA sur le dossier de sortie renseigné, sans refaire le tri."""
        output_path = Path(self.output_entry.get())
        if not output_path.exists():
            self._log(f"ERREUR: dossier de sortie introuvable: {output_path}")
            return
        if not self._has_gemini_key():
            self._log("Review IA indisponible : aucune clé IA configurée (fournie par l'abonnement).")
            return
        self._apply_review_model()
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self.progress.set(0)
        self.stop_event = threading.Event()
        self.start_btn.configure(state="disabled")
        self.review_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self._start_timer()
        self._keep_awake.start()

        def worker():
            try:
                from review_ai import review_output
                review_output(str(output_path), on_event=self.event_queue.put,
                              stop_event=self.stop_event, workers=4)
            except Exception as exc:
                self.event_queue.put({"type": "fatal", "error": str(exc)})
            finally:
                self.event_queue.put({"type": "all_done"})

        threading.Thread(target=worker, daemon=True).start()

    def _apply_preset(self, name):
        for key, val in PRESETS.get(name, {}).items():
            if key in self.adv_fields:
                entry, _ = self.adv_fields[key]
                entry.delete(0, "end")
                entry.insert(0, val)
        self._update_estimate()

    def _auto_detect(self):
        info = detect_machine()
        self._gpu = info["gpu"]
        self._apply_preset(info["preset"])
        ram = f", {info['ram_gb']} Go RAM" if info["ram_gb"] else ""
        self.detect_label.configure(
            text=f"🔍 {info['why']}{ram} → préréglage « {info['preset']} » appliqué.")
        self._update_estimate()

    # ── Estimation du temps par vidéo (auto-calibrée sur les runs reels) ────
    def _current_imgsz(self) -> int:
        try:
            return int(self.adv_fields["yolo_imgsz"][0].get())
        except (ValueError, KeyError, AttributeError):
            return 512

    def _run_signature(self, ocr_key: str, imgsz: int) -> str:
        return f"{self._gpu}|{ocr_key}|{imgsz}"

    def _estimate_seconds(self, ocr_key: str, imgsz: int):
        """Retourne (secondes_par_video, source) — 'mesuré' si on a des données, sinon 'estimé'."""
        sig = self._run_signature(ocr_key, imgsz)
        stats = load_timing_stats()
        if sig in stats and stats[sig].get("n", 0) >= 1:
            return stats[sig]["avg"], "mesuré"
        base = _BASE_SEC.get(self._gpu, 8.0)
        sec = base * _OCR_FACTOR.get(ocr_key, 1.0) * (imgsz / 512.0) ** 1.3
        return sec, "estimé"

    def _update_estimate(self, *_):
        ocr_key = "server"
        sec, source = self._estimate_seconds(ocr_key, self._current_imgsz())
        self.estimate_label.configure(
            text=f"⏱ ≈ {human_duration(sec)} / vidéo · {source}")

    # ── Compteur temps réel ───────────────────────────────────────────────
    def _start_timer(self):
        self._t0 = time.monotonic()
        self._timer_running = True
        self._tick()

    def _tick(self):
        if not self._timer_running:
            return
        s = int(time.monotonic() - self._t0)
        self.timer_label.configure(text=f"⏱ {s // 60:02d}:{s % 60:02d}")
        self.after(1000, self._tick)

    def _stop_timer(self):
        self._timer_running = False

    @staticmethod
    def _pretty_model_name(filename: str) -> str:
        """'apex-2.pt' -> 'Apex 2' (sans extension, tirets/underscores en espaces,
        majuscule a chaque mot)."""
        stem = Path(filename).stem
        return " ".join(w.capitalize() for w in re.split(r"[-_\s]+", stem) if w)

    def _refresh_models(self):
        models = sorted(MODELS_DIR.glob("*.pt"))
        # Affichage embelli, mais on garde la correspondance vers le vrai fichier .pt.
        self.model_files = {self._pretty_model_name(m.name): m.name for m in models}
        values = list(self.model_files.keys()) if models else ["aucun .pt dans models"]
        self.model_menu.configure(values=values)
        self.model_menu.set(values[0])

    def _pick_startlist(self):
        f = filedialog.askopenfilename(filetypes=[("CSV/Texte", "*.csv *.txt"), ("Tous", "*.*")])
        if f:
            dest = CACHE_DIR / "startlist.csv"
            shutil.copy(f, dest)
            self.startlist_path = str(dest)
            self.startlist_label.configure(text=Path(f).name, text_color="#3a3")

    def _clear_startlist(self):
        self.startlist_path = ""
        self.startlist_label.configure(text="Aucune liste", text_color="gray")

    def _log(self, msg):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def start(self):
        input_path = Path(self.input_entry.get())
        output_path = Path(self.output_entry.get())
        model_file = MODELS_DIR / getattr(self, "model_files", {}).get(
            self.model_menu.get(), self.model_menu.get())
        if not input_path.exists():
            self._log(f"ERREUR: dossier d'entrée introuvable: {input_path}")
            return
        if not model_file.exists():
            self._log("ERREUR: aucun modèle .pt sélectionné")
            return
        ocr_key = "server"
        output_path.mkdir(parents=True, exist_ok=True)
        is_photo = self.media_mode.get() == "📷 Photos"

        # Paramètres avancés (repliés) : machine puissante -> valeurs plus hautes.
        # Communs aux deux modes -> lus une seule fois.
        adv_types = {
            "yolo_imgsz": int, "top_k_candidates": int, "min_distinct_frames": int,
            "yolo_conf": float, "ocr_min_confidence": float, "sharpness_min": float,
        }
        adv_values = {}
        for key, (entry, default) in self.adv_fields.items():
            caster = adv_types[key]
            try:
                adv_values[key] = caster(entry.get())
            except ValueError:
                adv_values[key] = caster(default)

        if is_photo:
            # Mode photo : une seule observation par fichier -> ni cadence
            # d'analyse, ni multi-passages, ni rangement/marge de clip vidéo.
            params = {
                "resume": self.resume.get(),
                "startlist_path": self.startlist_path or None,
                "startlist_strict": self.startlist_strict.get(),
                "move_photo": self.move_video.get(),
                "ocr_choice": ocr_key,
                "early_accept": self.early_accept.get(),
                "fast_variants": self.fast_variants.get(),
                "recognition_only": not self.enable_detection.get(),
                "debug": self.debug.get(),
                "yolo_imgsz": adv_values["yolo_imgsz"],
                "top_k_candidates": adv_values["top_k_candidates"],
                "yolo_conf": adv_values["yolo_conf"],
                "ocr_min_confidence": adv_values["ocr_min_confidence"],
                "sharpness_min": adv_values["sharpness_min"],
            }
        else:
            # Le "pas de frames" fixe n'est plus exposé : l'UI pilote la cadence via
            # "Images analysées / seconde" (0 = automatique -> repli sur ce pas de 3).
            frame_step = 3
            try:
                target_fps = max(0.0, float(self.target_fps.get()))
            except ValueError:
                target_fps = 0.0
            try:
                gap = float(self.passage_gap.get())
            except ValueError:
                gap = 2.0
            try:
                margin = float(self.video_margin.get())
            except ValueError:
                margin = 5.0
            try:
                passage_min = int(self.passage_min_frames.get())
            except ValueError:
                passage_min = 2

            params = {
                "frame_step": frame_step,
                "target_analyze_fps": target_fps,
                "resume": self.resume.get(),
                "passage_gap_seconds": gap,
                "min_passage_distinct_frames": passage_min,
                "multi_passage": self.multi_passage.get(),
                "video_output": self.video_output.get(),
                "video_margin_seconds": margin,
                "move_video": self.move_video.get(),
                "startlist_path": self.startlist_path or None,
                "startlist_strict": self.startlist_strict.get(),
                "ocr_choice": ocr_key,
                "early_accept": self.early_accept.get(),
                "fast_variants": self.fast_variants.get(),
                "recognition_only": not self.enable_detection.get(),  # reco seule par défaut
                "debug": self.debug.get(),
                **adv_values,
            }
        # Signature de config pour calibrer/mesurer le temps par vidéo.
        self._run_sig = self._run_signature(ocr_key, self._current_imgsz())

        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self.progress.set(0)
        self.stop_event = threading.Event()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self._start_timer()
        self._keep_awake.start()  # empêche la veille pendant le tri (et la review)

        review_enabled = self.review_after.get()
        if review_enabled:
            self._apply_review_model()
            if not self._has_gemini_key():
                self._log("⚠️ Review IA cochée mais aucune clé IA configurée — la review sera ignorée.")

        self._last_summary = None
        self._last_output_dir = output_path

        def worker():
            try:
                run_pipeline_for_model(
                    input_dir=str(input_path), output_dir=str(output_path),
                    model_path=str(model_file), on_event=self.event_queue.put,
                    stop_event=self.stop_event,
                    media_mode=("photo" if is_photo else "video"), **params,
                )
                # Enchaîne la review IA si demandée (et clé présente, pas d'arrêt).
                if review_enabled and self._has_gemini_key() and not self.stop_event.is_set():
                    self.event_queue.put({"type": "info",
                                          "message": "──────  Review IA (Gemini)  ──────"})
                    try:
                        from review_ai import review_output
                        review_output(str(output_path), on_event=self.event_queue.put,
                                      stop_event=self.stop_event, workers=4)
                    except Exception as exc:
                        self.event_queue.put({"type": "info", "message": f"Review IA échouée : {exc}"})
            except Exception as exc:
                self.event_queue.put({"type": "fatal", "error": str(exc)})
            finally:
                self.event_queue.put({"type": "all_done"})

        threading.Thread(target=worker, daemon=True).start()

    def stop(self):
        self.stop_event.set()
        self._log("Arrêt demandé…")

    def _poll(self):
        try:
            while True:
                self._handle(self.event_queue.get_nowait())
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _handle(self, e):
        t = e.get("type")
        if t == "info" or t == "review_info":
            self._log(e.get("message", ""))
        # ── Événements de la review IA ──
        elif t == "review_start":
            self.status.configure(text=f"Review IA : {e.get('total', 0)} crops à vérifier…")
            self._log(f"Review IA (Gemini) : {e.get('total', 0)} crops à vérifier")
            self.progress.set(0)
        elif t == "review_progress":
            d, tot = int(e.get("done", 0)), max(int(e.get("total", 1)), 1)
            self.progress.set(d / tot)
            self.status.configure(text=f"Review IA {d}/{tot}")
            # On logge CHAQUE item (l'utilisateur veut tous les logs).
            self._log(f"  [{d}/{tot}] {e.get('crop', '')} : {e.get('current')} → "
                      f"{e.get('read')} ({e.get('decision')})")
        elif t == "review_item_error":
            self._log(f"  ⚠️ erreur sur {e.get('crop', '')} : {e.get('error', '')}")
        elif t == "review_no_internet" or t == "review_quota":
            self._log("⚠️ " + e.get("message", ""))
        elif t == "review_error":
            self._log("Review IA : " + e.get("message", ""))
        elif t == "review_done":
            c = e.get("calls", 0)
            err = e.get("errors", 0)
            errtxt = f" · ⚠️ {err} erreurs" if err else ""
            self._log(f"Review IA finie : {c} appels · {e.get('ok', 0)} confirmés · "
                      f"{e.get('moved', 0)} corrigés · {e.get('flagged', 0)} à vérifier · "
                      f"{e.get('unreadable', 0)} illisibles{errtxt} — _REVIEW_IA.csv")
            self.status.configure(text="✅ Review IA terminée")
        elif t == "scan_done":
            label = "Photos trouvées" if self.media_mode.get() == "📷 Photos" else "Vidéos trouvées"
            self.status.configure(text=f"{label} : {e.get('total_videos', 0)}")
        elif t == "video_start":
            i, tot = int(e.get("index", 0)), max(int(e.get("total", 1)), 1)
            self.status.configure(text=f"Traitement {i}/{tot} : {e.get('video_name', '')}")
            self.progress.set((i - 1) / tot)
        elif t == "passage_done":
            flag = "" if e.get("reliable", True) else "  [À VÉRIFIER]"
            self._log(f"    passage {e.get('timecode', '')} -> {e.get('number', '')}{flag}")
        elif t == "video_done":
            i, tot = int(e.get("index", 0)), max(int(e.get("total", 1)), 1)
            self.progress.set(i / tot)
            if e.get("status") == "success":
                self._log(f"[{i}/{tot}] OK {e.get('video_name', '')} -> {e.get('number')} "
                          f"({e.get('passages', 0)} passage(s))")
            elif e.get("status") == "illegible":
                self._log(f"[{i}/{tot}] ILLISIBLE {e.get('video_name', '')} "
                          f"(voiture vue, numéro illisible -> _A_VERIFIER/_ILLISIBLE)")
            else:
                self._log(f"[{i}/{tot}] AUCUN_RÉSULTAT {e.get('video_name', '')}")
        elif t == "finished":
            s = e.get("summary", {})
            self._stop_timer()
            secs = int(s.get("elapsed_seconds", 0))
            self.timer_label.configure(text=f"⏱ {secs // 60:02d}:{secs % 60:02d}")
            duree = human_duration(s.get("elapsed_seconds", 0))
            self.status.configure(text=f"✅ Traitement terminé en {duree}")
            self._log(f"Temps de traitement : {duree}")
            # Auto-calibration : on memorise le temps reel/video pour cette config.
            tot = int(s.get("total", 0))
            if self._run_sig and tot > 0:
                stats = load_timing_stats()
                st = stats.get(self._run_sig, {"avg": 0.0, "n": 0})
                new_n = st["n"] + tot
                st["avg"] = (st["avg"] * st["n"] + float(s.get("elapsed_seconds", 0))) / new_n
                st["n"] = new_n
                stats[self._run_sig] = st
                save_timing_stats(stats)
                self._update_estimate()
            self._log(f"Résumé : classées={s.get('success', 0)} passages={s.get('passages_total', 0)} "
                      f"sans_résultat={s.get('no_ocr', 0)}")
            self._last_summary = s
        elif t == "fatal":
            self._log(f"ERREUR FATALE : {e.get('error', '')}")
        elif t == "all_done":
            self._stop_timer()
            self._keep_awake.stop()  # ré-autorise la veille
            self.start_btn.configure(state="normal")
            if hasattr(self, "review_btn"):
                self.review_btn.configure(state="normal")
            self.stop_btn.configure(state="disabled")
            self.progress.set(1)
            self._show_run_recap()

    def _show_run_recap(self):
        """Compte rendu affiché à la fin d'un traitement : classées / à vérifier / erreurs."""
        s = self._last_summary
        self._last_summary = None
        if not s:
            return
        total = int(s.get("total", 0))
        success = int(s.get("success", 0))
        no_ocr = int(s.get("no_ocr", 0))
        errors = int(s.get("errors", 0))
        stopped = bool(s.get("stopped"))
        taux = f"{(success / total * 100):.0f} %" if total else "—"
        lines = [
            f"{success}/{total} classées avec succès ({taux})",
            f"{no_ocr} à vérifier manuellement (_A_VERIFIER / _SANS_RESULTAT)",
        ]
        if errors:
            lines.append(f"⚠️ {errors} erreur(s) pendant le traitement")
        if stopped:
            lines.append("(arrêt demandé en cours de route — traitement incomplet)")
        message = "\n".join(lines)
        if s.get("recap_csv"):
            message += f"\n\nRécap détaillé : {s['recap_csv']}"
        if no_ocr > 0 and self._last_output_dir:
            if messagebox.askyesno("Traitement terminé", message + "\n\nOuvrir le dossier « À vérifier » ?"):
                from engine import DOUBT_FOLDER
                target = self._last_output_dir / DOUBT_FOLDER
                folder = target if target.exists() else self._last_output_dir
                self._open_folder(folder)
        else:
            messagebox.showinfo("Traitement terminé", message)

    @staticmethod
    def _open_folder(folder: Path):
        try:
            if sys.platform == "darwin":
                subprocess.run(["open", str(folder)])
            elif sys.platform == "win32":
                os.startfile(str(folder))  # noqa: S606
            else:
                subprocess.run(["xdg-open", str(folder)])
        except Exception:
            pass


# ════════════════════════════════════════════════════════════════════════════
class MontagePage(ctk.CTkFrame):
    """Éditeur de montage : import, infos, clips réordonnables, découpe, export."""
    def __init__(self, master):
        super().__init__(master, fg_color="transparent")
        self.event_queue: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.videos = []          # list de dicts {path,name,duration,start(StringVar),end(StringVar)}
        self.logo_path = ""
        self.selected = None
        self._thumb_refs = []     # garder les CTkImage en vie

        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2)
        self.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(self, text="Créer un montage", font=F_TITLE).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 12))

        # ── Colonne gauche : import + liste des clips ──
        left = ctk.CTkFrame(self)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(1, weight=1)

        imp = ctk.CTkFrame(left, fg_color="transparent")
        imp.grid(row=0, column=0, sticky="ew", padx=10, pady=10)
        imp.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(imp, text="Importer un dossier", command=self._import_folder).grid(row=0, column=0)
        self.folder_label = ctk.CTkLabel(imp, text="Aucun dossier", text_color="gray", anchor="w")
        self.folder_label.grid(row=0, column=1, sticky="w", padx=10)

        self.clip_list = ctk.CTkScrollableFrame(left, label_text="Clips")
        self.clip_list.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))
        self.clip_list.grid_columnconfigure(0, weight=1)

        # ── Colonne droite : infos + aperçu + export ──
        right = ctk.CTkScrollableFrame(self, label_text="Présentation & export")
        right.grid(row=1, column=1, sticky="nsew", padx=(8, 0))
        right.grid_columnconfigure(0, weight=1)

        self.meta = {}
        for key, label in [("rallye", "Rallye"), ("date", "Date"),
                           ("pilote", "Pilote"), ("copilote", "Copilote"),
                           ("monteur", "Monteur")]:
            ctk.CTkLabel(right, text=label).pack(anchor="w", padx=12, pady=(6, 0))
            ent = ctk.CTkEntry(right)
            ent.pack(fill="x", padx=12)
            self.meta[key] = ent

        logo_row = ctk.CTkFrame(right, fg_color="transparent")
        logo_row.pack(fill="x", padx=12, pady=8)
        ctk.CTkButton(logo_row, text="Logo…", width=80, command=self._pick_logo).pack(side="left")
        self.logo_label = ctk.CTkLabel(logo_row, text="Aucun logo", text_color="gray")
        self.logo_label.pack(side="left", padx=8)

        ctk.CTkLabel(right, text="Aperçu du clip sélectionné", font=F_SECTION).pack(anchor="w", padx=12, pady=(8, 4))
        self.preview_start = ctk.CTkLabel(right, text="début", fg_color="gray20", height=120)
        self.preview_start.pack(fill="x", padx=12, pady=2)
        self.preview_end = ctk.CTkLabel(right, text="fin", fg_color="gray20", height=120)
        self.preview_end.pack(fill="x", padx=12, pady=2)
        ctk.CTkButton(right, text="Rafraîchir l'aperçu", fg_color="gray30",
                      command=self._refresh_preview).pack(fill="x", padx=12, pady=(4, 8))

        # Montage AUTOMATIQUE : on règle seulement les marges (aucun trim manuel).
        ctk.CTkLabel(right, text="Découpe automatique",
                     font=F_SECTION).pack(anchor="w", padx=12, pady=(8, 2))
        params = ctk.CTkFrame(right, fg_color="transparent")
        params.pack(fill="x", padx=12, pady=(0, 4))
        ctk.CTkLabel(params, text="Marge avant/après · s").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.margin_entry = ctk.CTkEntry(params, width=60)
        self.margin_entry.insert(0, "2")
        self.margin_entry.grid(row=0, column=1, padx=(0, 16))
        ctk.CTkLabel(params, text="Intro max · s").grid(row=0, column=2, sticky="w", padx=(0, 6))
        self.intro_entry = ctk.CTkEntry(params, width=60)
        self.intro_entry.insert(0, "7")
        self.intro_entry.grid(row=0, column=3)
        ctk.CTkLabel(right, text="1er clip : présentation du début jusqu'à l'arrivée de la voiture",
                     text_color="gray", font=("Segoe UI", 11)).pack(anchor="w", padx=12)
        self.generate_btn = ctk.CTkButton(right, text="Générer le montage", height=42,
                                          font=("Segoe UI", 14, "bold"), command=self.generate)
        self.generate_btn.pack(fill="x", padx=12, pady=(6, 4))
        self.mtg_status = ctk.CTkLabel(right, text="", anchor="w", text_color="gray")
        self.mtg_status.pack(fill="x", padx=12)
        self.mtg_log = ctk.CTkTextbox(right, font=F_MONO, height=130)
        self.mtg_log.pack(fill="x", padx=12, pady=(4, 12))
        self.mtg_log.configure(state="disabled")

        self.after(100, self._poll)

    # ── Import ──
    def _import_folder(self):
        d = filedialog.askdirectory()
        if not d:
            return
        folder = Path(d)
        self.folder_label.configure(text=folder.name, text_color="#3a3")
        files = sorted([p for p in folder.iterdir()
                        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS])
        self.videos = []
        for p in files:
            dur = get_video_duration(str(p))
            self.videos.append({"path": str(p), "name": p.name, "duration": dur})
        self.selected = 0 if self.videos else None
        self._rebuild_list()
        self._refresh_preview()

    def _pick_logo(self):
        f = filedialog.askopenfilename(filetypes=[("Images", "*.png *.jpg *.jpeg"), ("Tous", "*.*")])
        if f:
            dest = CACHE_DIR / ("logo" + Path(f).suffix)
            shutil.copy(f, dest)
            self.logo_path = str(dest)
            self.logo_label.configure(text=Path(f).name, text_color="#3a3")

    # ── Liste des clips ──
    def _rebuild_list(self):
        for w in self.clip_list.winfo_children():
            w.destroy()
        for idx, v in enumerate(self.videos):
            row = ctk.CTkFrame(self.clip_list,
                               fg_color=("gray85", "gray25") if idx == self.selected else "transparent")
            row.grid(row=idx, column=0, sticky="ew", pady=2)
            row.grid_columnconfigure(1, weight=1)

            ctk.CTkLabel(row, text=f"{idx + 1}", width=24).grid(row=0, column=0, padx=4)
            name = v["name"] if len(v["name"]) <= 30 else v["name"][:28] + "…"
            lbl = ctk.CTkLabel(row, text=f"{name}  ({fmt_time(v['duration'])})", anchor="w")
            lbl.grid(row=0, column=1, sticky="w")

            arrows = ctk.CTkFrame(row, fg_color="transparent")
            arrows.grid(row=0, column=2, padx=4)
            ctk.CTkButton(arrows, text="▲", width=30, command=lambda i=idx: self._move(i, -1)).pack(side="left", padx=1)
            ctk.CTkButton(arrows, text="▼", width=30, command=lambda i=idx: self._move(i, 1)).pack(side="left", padx=1)

            for widget in (row, lbl):
                widget.bind("<Button-1>", lambda _e, i=idx: self._select(i))

    def _select(self, idx):
        self.selected = idx
        self._rebuild_list()
        self._refresh_preview()

    def _move(self, idx, delta):
        j = idx + delta
        if 0 <= j < len(self.videos):
            self.videos[idx], self.videos[j] = self.videos[j], self.videos[idx]
            if self.selected == idx:
                self.selected = j
            self._rebuild_list()

    def _refresh_preview(self):
        if self.selected is None or not self.videos:
            return
        v = self.videos[self.selected]
        self._thumb_refs = []
        # Protégé : la gestion d'images de CTkLabel peut planter ("pyimage...").
        try:
            ts = make_thumbnail(v["path"], 0.0)
            te = make_thumbnail(v["path"], max(0.0, v["duration"] - 0.3))
            if ts:
                self._thumb_refs.append(ts)
                self.preview_start.configure(image=ts, text="")
            if te:
                self._thumb_refs.append(te)
                self.preview_end.configure(image=te, text="")
        except Exception:
            pass

    # ── Génération ──
    def _mlog(self, msg):
        self.mtg_log.configure(state="normal")
        self.mtg_log.insert("end", msg + "\n")
        self.mtg_log.see("end")
        self.mtg_log.configure(state="disabled")

    @staticmethod
    def _resolve_model():
        """Modèle YOLO pour détecter le passage de la voiture (préfère apex/rallye)."""
        models = sorted(MODELS_DIR.glob("*.pt"))
        if not models:
            return None
        for pref in ("apex", "rallye"):
            for m in models:
                if pref in m.stem.lower():
                    return str(m)
        return str(models[0])

    def generate(self):
        if not self.videos:
            self._mlog("Aucune vidéo importée.")
            return
        # Montage AUTO : on ne transmet QUE l'ordre (la découpe est détectée).
        items = [{"path": v["path"]} for v in self.videos]
        metadata = {k: e.get() for k, e in self.meta.items()}
        metadata["logo"] = self.logo_path
        try:
            margin = float(self.margin_entry.get())
        except ValueError:
            margin = 2.0
        try:
            intro_max = float(self.intro_entry.get())
        except ValueError:
            intro_max = 7.0
        model_path = self._resolve_model()
        if not model_path:
            self._mlog("Aucun modèle YOLO dans src/models — requis pour détecter le passage.")
            return
        out = filedialog.asksaveasfilename(defaultextension=".mp4",
                                           initialfile="montage_final.mp4",
                                           filetypes=[("Vidéo MP4", "*.mp4")])
        if not out:
            return

        self.mtg_log.configure(state="normal")
        self.mtg_log.delete("1.0", "end")
        self.mtg_log.configure(state="disabled")
        self.stop_event = threading.Event()
        self.generate_btn.configure(state="disabled")

        def worker():
            try:
                build_auto_montage(items, metadata, out, model_path=model_path,
                                   margin=margin, intro_max=intro_max,
                                   on_event=self.event_queue.put, stop_event=self.stop_event)
            except Exception as exc:
                self.event_queue.put({"type": "fatal", "error": str(exc)})
            finally:
                self.event_queue.put({"type": "all_done"})

        threading.Thread(target=worker, daemon=True).start()

    def _poll(self):
        try:
            while True:
                self._handle(self.event_queue.get_nowait())
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _handle(self, e):
        t = e.get("type")
        if t in ("titled_start", "auto_start"):
            self.mtg_status.configure(text=f"Montage auto de {e.get('total', 0)} clip(s)…")
        elif t in ("titled_step", "auto_step"):
            self._mlog(e.get("message", ""))
        elif t in ("titled_done", "auto_done"):
            if e.get("ok"):
                self.mtg_status.configure(text="Montage terminé ✓", text_color="#3a3")
                self._mlog(f"Export : {e.get('output', '')}")
            else:
                self.mtg_status.configure(text="Échec du montage", text_color="#c44")
        elif t in ("titled_stopped", "auto_stopped"):
            self.mtg_status.configure(text="Arrêté")
        elif t == "montage_error":
            self._mlog(f"ERREUR : {e.get('message', '')}")
        elif t == "fatal":
            self._mlog(f"ERREUR FATALE : {e.get('error', '')}")
        elif t == "all_done":
            self.generate_btn.configure(state="normal")


# ════════════════════════════════════════════════════════════════════════════
class ReviewPage(ctk.CTkFrame):
    """Vérification du tri avant publication.

    Affiche les dossiers produits par le moteur (numéros + _A_VERIFIER +
    _SANS_RESULTAT), permet de déplacer un clip vers le bon numéro, d'en créer
    un, ou de supprimer un clip parasite. C'est l'étape de contrôle humain
    avant l'upload vers la plateforme (Lot 1).
    """
    DOUBT = "_A_VERIFIER"
    NORES = "_SANS_RESULTAT"

    def __init__(self, master, classify_page=None):
        super().__init__(master, fg_color="transparent")
        self.classify_page = classify_page
        self.output_dir = None
        self.current_folder = None   # Path du dossier sélectionné (dont on liste les clips)
        self.expanded = set()        # Paths des noeuds dépliés (arbre des numéros)
        self.current_clip = None
        self._thumb_ref = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(self, text="Vérifier le tri", font=F_TITLE).grid(
            row=0, column=0, sticky="w", padx=4, pady=(0, 12))

        # Barre dossier
        bar = ctk.CTkFrame(self)
        bar.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        bar.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(bar, text="Charger un dossier…", width=160,
                      command=self._pick_folder).grid(row=0, column=0, padx=10, pady=10)
        self.folder_label = ctk.CTkLabel(bar, text="Aucun dossier", text_color="gray", anchor="w")
        self.folder_label.grid(row=0, column=1, sticky="w", padx=6)
        ctk.CTkButton(bar, text="Depuis le dernier tri", width=150,
                      command=self._load_from_classify).grid(row=0, column=2, padx=6)
        ctk.CTkButton(bar, text="↻", width=40, command=self._refresh).grid(row=0, column=4, padx=(6, 10))

        # Zone principale : 3 colonnes (numéros | clips | aperçu+actions)
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.grid(row=2, column=0, sticky="nsew")
        main.grid_columnconfigure(0, weight=1)
        main.grid_columnconfigure(1, weight=1)
        main.grid_columnconfigure(2, weight=1)
        main.grid_rowconfigure(0, weight=1)

        # Col 0 : numéros
        col0 = ctk.CTkFrame(main)
        col0.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        col0.grid_columnconfigure(0, weight=1)
        col0.grid_rowconfigure(1, weight=1)
        col0_header = ctk.CTkFrame(col0, fg_color="transparent")
        col0_header.grid(row=0, column=0, sticky="ew", padx=10, pady=8)
        col0_header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(col0_header, text="Numéros", font=F_SECTION).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(col0_header, text="+ Nouveau", width=90,
                      command=self._create_folder).grid(row=0, column=1, sticky="e")
        self.numbers_list = ctk.CTkScrollableFrame(col0, fg_color="transparent")
        self.numbers_list.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 8))
        self.numbers_list.grid_columnconfigure(0, weight=1)
        self._bind_scroll(self.numbers_list)

        # Col 1 : clips du numéro
        col1 = ctk.CTkFrame(main)
        col1.grid(row=0, column=1, sticky="nsew", padx=6)
        col1.grid_columnconfigure(0, weight=1)
        col1.grid_rowconfigure(1, weight=1)
        self.clips_title = ctk.CTkLabel(col1, text="Clips", font=F_SECTION)
        self.clips_title.grid(row=0, column=0, sticky="w", padx=10, pady=8)
        self.clips_list = ctk.CTkScrollableFrame(col1, fg_color="transparent")
        self.clips_list.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 8))
        self.clips_list.grid_columnconfigure(0, weight=1)

        # Col 2 : aperçu + actions
        col2 = ctk.CTkFrame(main)
        col2.grid(row=0, column=2, sticky="nsew", padx=(6, 0))
        col2.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(col2, text="Aperçu", font=F_SECTION).grid(row=0, column=0, sticky="w", padx=10, pady=8)
        # tkinter.Label (et non CTkLabel) : la gestion d'image de CTkLabel est buggée
        # (références d'images Tk détruites -> "image pyimageN doesn't exist").
        _pbg = "gray17" if ctk.get_appearance_mode() == "Dark" else "gray86"
        self.preview = Label(col2, text="Sélectionne un clip", fg="gray",
                             bg=_pbg, cursor="hand2")
        self.preview.grid(row=1, column=0, padx=10, pady=6, sticky="ew")
        self.preview.bind("<Button-1>", lambda e: self._open_current_in_player())
        self._preview_photo = None
        self.clip_name = ctk.CTkLabel(col2, text="", text_color="gray", wraplength=260)
        self.clip_name.grid(row=2, column=0, padx=10, pady=(0, 4))
        self.open_btn = ctk.CTkButton(col2, text="▶ Ouvrir dans le lecteur",
                                      command=self._open_current_in_player)
        self.open_btn.grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 8))

        actions = ctk.CTkFrame(col2, fg_color="transparent")
        actions.grid(row=4, column=0, sticky="ew", padx=10, pady=6)
        actions.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(actions, text="Déplacer vers le numéro :").grid(row=0, column=0, sticky="w")
        self.move_combo = ctk.CTkComboBox(actions, values=[])
        self.move_combo.grid(row=1, column=0, sticky="ew", pady=(2, 6))
        ctk.CTkButton(actions, text="Déplacer le clip", command=self._move_clip).grid(
            row=2, column=0, sticky="ew", pady=2)
        ctk.CTkButton(actions, text="Supprimer le clip", fg_color="#a33", hover_color="#c44",
                      command=self._delete_clip).grid(row=3, column=0, sticky="ew", pady=2)
        ctk.CTkButton(actions, text="🗑 Supprimer ce dossier vide", fg_color="gray35",
                      hover_color="#a33", command=self._delete_folder).grid(
            row=4, column=0, sticky="ew", pady=(8, 2))

        self.status = ctk.CTkLabel(col2, text="", text_color="gray", wraplength=260)
        self.status.grid(row=5, column=0, sticky="w", padx=10, pady=(16, 8))

    # ── Chargement du dossier ────────────────────────────────────────────
    def _pick_folder(self):
        d = filedialog.askdirectory(title="Dossier de sortie du tri")
        if d:
            self.output_dir = Path(d)
            self._refresh()

    def _export_recap(self):
        """Régénère _RECAP.csv depuis l'état ACTUEL des dossiers (corrections incluses)."""
        if not self.output_dir:
            messagebox.showwarning("Récap CSV", "Charge d'abord un dossier de sortie.")
            return
        from engine import export_recap_from_folder
        path = export_recap_from_folder(str(self.output_dir))
        if not path:
            messagebox.showerror("Récap CSV", "Échec de l'export du récap.")
            return
        messagebox.showinfo("Récap CSV",
                            f"Récap exporté (reflète l'état actuel des dossiers) :\n{path}")
        try:
            if sys.platform == "darwin":
                subprocess.run(["open", "-R", path], check=False)
            elif sys.platform.startswith("win"):
                os.startfile(os.path.dirname(path))  # noqa: type ignore[attr-defined]
            else:
                subprocess.run(["xdg-open", os.path.dirname(path)], check=False)
        except Exception:
            pass

    def _load_from_classify(self):
        if self.classify_page is None:
            return
        path = self.classify_page.output_entry.get().strip()
        if path:
            self.output_dir = Path(path)
            self._refresh()
        else:
            self.status.configure(text="Aucun dossier de sortie défini dans 'Classer'.")

    @staticmethod
    def _natural_key(name: str):
        """Tri 'numéro' croissant tolérant au texte : 0A < 00A < 1 < 2 < 10 < 10A.
        Les chiffres comptent par valeur (0 == 00), le texte vient après, et la
        longueur départage les égalités (0A avant 00A)."""
        chunks = []
        for part in re.split(r"(\d+)", name):
            if part.isdigit():
                chunks.append((0, int(part)))   # nombre : trié par valeur
            elif part:
                chunks.append((1, part))        # texte : après les nombres
        return (chunks, len(name), name)

    @staticmethod
    def _clips_in(folder: Path):
        return sorted([f for f in folder.iterdir()
                       if f.is_file() and f.suffix.lower() in VIDEO_EXTENSIONS])

    def _subdirs(self, folder: Path):
        try:
            return sorted([d for d in folder.iterdir() if d.is_dir()],
                          key=lambda d: self._natural_key(d.name))
        except Exception:
            return []

    def _top_level(self):
        """Dossiers de 1er niveau à afficher : numéros + _A_VERIFIER + _SANS_RESULTAT
        (on masque les dossiers techniques _DEBUG, _MONTAGES...)."""
        if not self.output_dir or not self.output_dir.exists():
            return []
        out = []
        for d in sorted(self.output_dir.iterdir(), key=lambda d: self._natural_key(d.name)):
            if not d.is_dir():
                continue
            if d.name.startswith("_") and d.name not in (self.DOUBT, self.NORES):
                continue  # _DEBUG, _MONTAGES, etc.
            out.append(d)
        return out

    def _real_numbers(self):
        """Numéros 'propres' (racine) pour la cible de déplacement."""
        if not self.output_dir or not self.output_dir.exists():
            return []
        return [d.name for d in sorted(self.output_dir.iterdir(), key=lambda d: self._natural_key(d.name))
                if d.is_dir() and not d.name.startswith("_")]

    def _toggle_node(self, folder: Path):
        if folder in self.expanded:
            self.expanded.discard(folder)
        else:
            self.expanded.add(folder)
        self._rebuild_numbers()

    def _render_node(self, folder: Path, depth: int):
        subdirs = self._subdirs(folder)
        indent = (10 + depth * 16, 0)
        if subdirs:
            # Noeud DÉPLIABLE (ex: _A_VERIFIER) : clic = ouvrir/fermer le dropdown.
            arrow = "▾" if folder in self.expanded else "▸"
            color = "#7a5a00" if folder.name == self.DOUBT else None
            btn = ctk.CTkButton(self.numbers_list, text=f"{arrow} {folder.name}  ({len(subdirs)})",
                                anchor="w", fg_color=color,
                                command=lambda f=folder: self._toggle_node(f))
            btn.grid(row=self._nrow, column=0, sticky="ew", pady=2, padx=indent)
            self._bind_scroll(btn)
            self._nrow += 1
            if folder in self.expanded:
                for sd in subdirs:
                    self._render_node(sd, depth + 1)
        else:
            # Feuille : clic = lister les clips.
            n = len(self._clips_in(folder))
            color = "#7a2a2a" if folder.name == self.NORES else None
            btn = ctk.CTkButton(self.numbers_list, text=f"{folder.name}   ({n})", anchor="w",
                                fg_color=color,
                                command=lambda f=folder: self._select_folder(f))
            btn.grid(row=self._nrow, column=0, sticky="ew", pady=2, padx=indent)
            self._bind_scroll(btn)
            self._nrow += 1

    def _rebuild_numbers(self):
        """(Re)construit la colonne des numéros sous forme d'arbre dépliable."""
        for w in self.numbers_list.winfo_children():
            w.destroy()
        self._nrow = 0
        for d in self._top_level():
            self._render_node(d, 0)
        # Conserve le numéro cible déjà choisi (sinon on ne peut plus déplacer).
        prev = self.move_combo.get()
        self.move_combo.configure(values=self._real_numbers() + [self.NORES])
        if prev:
            self.move_combo.set(prev)

    def _refresh(self):
        """Chargement complet d'un dossier (réinitialise la sélection)."""
        self.folder_label.configure(
            text=str(self.output_dir) if self.output_dir else "Aucun dossier",
            text_color="#3a3" if self.output_dir else "gray")
        self._rebuild_numbers()
        self.current_folder = None
        self.current_clip = None
        for w in self.clips_list.winfo_children():
            w.destroy()
        self.clips_title.configure(text="Clips")
        self.preview.configure(image="", text="Sélectionne un clip")
        self.clip_name.configure(text="")

    def _rescan_keep_selection(self):
        """Après déplacement/suppression : maj des compteurs et RE-liste le dossier
        courant (seul le clip touché disparaît, on reste sur le même numéro)."""
        folder = self.current_folder
        self._rebuild_numbers()
        self.current_clip = None
        self.preview.configure(image="", text="Sélectionne un clip")
        self.clip_name.configure(text="")
        if folder and folder.exists():
            self._select_folder(folder)
        else:  # le dossier courant est devenu vide / supprimé
            for w in self.clips_list.winfo_children():
                w.destroy()
            self.clips_title.configure(text="Clips")
            self.current_folder = None

    # ── Sélection ────────────────────────────────────────────────────────
    def _crop_for_clip(self, clip: Path):
        """Le crop (.jpg) associé à un clip : on matche par le code caméra C\\d{4}
        (ex: C0785) présent à la fois dans le nom de la vidéo et du crop."""
        m = re.search(r"C\d{4}", clip.name)
        if m:
            code = m.group(0)
            for f in sorted(clip.parent.glob("*.jpg")):
                if code in f.name:
                    return f
        cand = clip.with_suffix(".jpg")
        return cand if cand.exists() else None

    @staticmethod
    def _image_thumb(path: Path, width: int = 76):
        """CTkImage d'une image fixe (crop) — ou None."""
        try:
            from PIL import Image
            img = Image.open(path).convert("RGB")
            h = max(1, int(img.height * (width / img.width)))
            return ctk.CTkImage(light_image=img, dark_image=img, size=(width, h))
        except Exception:
            return None

    def _open_in_player(self, path: Path):
        """Ouvre la vidéo dans le lecteur système (QuickTime/VLC/etc.)."""
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            elif sys.platform.startswith("win"):
                os.startfile(str(path))  # noqa: type
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as exc:
            self.status.configure(text=f"Lecture impossible : {exc}")

    def _open_current_in_player(self):
        if self.current_clip:
            self._open_in_player(self.current_clip)
        else:
            self.status.configure(text="Sélectionne d'abord un clip.")

    def _select_folder(self, folder: Path):
        self.current_folder = folder
        self.clips_title.configure(text=f"Clips — {folder.name}")
        for w in self.clips_list.winfo_children():
            w.destroy()
        self._clip_thumb_refs = []  # garde les CTkImage en vie
        self._clip_btns = []        # [(button, clip)] pour le surlignage
        self.clips_list.grid_columnconfigure(0, weight=1)
        clips = self._clips_in(folder)
        if not clips:
            ctk.CTkLabel(self.clips_list, text="Aucun clip", text_color="gray").grid(
                row=0, column=0, sticky="w", padx=6, pady=4)
            return
        for i, clip in enumerate(clips):
            crop = self._crop_for_clip(clip)
            thumb = self._image_thumb(crop) if crop else None
            if thumb is not None:
                self._clip_thumb_refs.append(thumb)
            # Un seul bouton plat (vignette + nom) = clic fiable.
            btn = ctk.CTkButton(self.clips_list, image=thumb, text="  " + clip.name,
                                compound="left", anchor="w", height=58,
                                fg_color=("gray90", "gray17"), hover_color=("gray80", "gray25"),
                                text_color=("gray10", "gray90"),
                                command=lambda c=clip: self._select_clip(c))
            btn.grid(row=i, column=0, sticky="ew", pady=2, padx=(0, 2))
            ctk.CTkButton(self.clips_list, text="▶", width=40,
                          command=lambda c=clip: self._open_in_player(c)).grid(
                row=i, column=1, pady=2)
            self._clip_btns.append((btn, clip))

    def _select_clip(self, clip: Path):
        self.current_clip = clip
        # Surligne le clip sélectionné (repère visuel clair).
        for btn, c in getattr(self, "_clip_btns", []):
            try:
                btn.configure(fg_color=("#bcd3ff", "#244a73") if c == clip else ("gray90", "gray17"))
            except Exception:
                pass
        self.clip_name.configure(text=clip.name)
        # Aperçu = le CROP via tkinter.Label + ImageTk (référence forte gardée).
        # La sélection ne doit JAMAIS casser à cause de l'aperçu -> tout est protégé.
        try:
            crop = self._crop_for_clip(clip)
            if crop:
                from PIL import Image, ImageTk
                img = Image.open(crop).convert("RGB")
                w = 240
                h = max(1, int(img.height * (w / img.width)))
                self._preview_photo = ImageTk.PhotoImage(img.resize((w, h)))
                self.preview.configure(image=self._preview_photo, text="")
            else:
                self._preview_photo = None
                self.preview.configure(image="", text="Pas de crop — clique ▶ pour lire la vidéo")
        except Exception:
            self._preview_photo = None
            self.preview.configure(image="", text="Aperçu indisponible — clique ▶ pour lire")

    def _bind_scroll(self, widget):
        """Molette sur la liste des numéros (col0) même par-dessus un bouton :
        customtkinter ne fait pas remonter l'évènement par défaut sur certains
        setups Windows, on scrolle donc directement le canvas de la liste."""
        def _on_wheel(event):
            canvas = self.numbers_list._parent_canvas
            if sys.platform.startswith("win"):
                canvas.yview_scroll(int(-event.delta / 120), "units")
            elif sys.platform == "darwin":
                canvas.yview_scroll(int(-event.delta), "units")
            else:
                canvas.yview_scroll(-1 if event.num == 4 else 1, "units")
        widget.bind("<MouseWheel>", _on_wheel, add=True)
        widget.bind("<Button-4>", _on_wheel, add=True)
        widget.bind("<Button-5>", _on_wheel, add=True)

    def _ask_folder_name(self):
        """Petite popup modale (pas plein ecran, contrairement a CTkInputDialog
        qui s'ouvre en grand sur certains setups) pour saisir un nom de dossier."""
        popup = ctk.CTkToplevel(self)
        popup.title("Nouveau dossier")
        popup.geometry("320x150")
        popup.resizable(False, False)
        popup.transient(self.winfo_toplevel())
        popup.grab_set()

        result = {"value": None}

        ctk.CTkLabel(popup, text="Nom du nouveau numéro (ex: 42, 0B) :").pack(padx=16, pady=(18, 6), anchor="w")
        entry = ctk.CTkEntry(popup)
        entry.pack(padx=16, pady=(0, 14), fill="x")
        entry.focus_set()

        def submit(_event=None):
            result["value"] = entry.get().strip()
            popup.destroy()

        def cancel():
            popup.destroy()

        btn_row = ctk.CTkFrame(popup, fg_color="transparent")
        btn_row.pack(padx=16, fill="x")
        btn_row.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkButton(btn_row, text="Annuler", fg_color="gray35", hover_color="gray25",
                      command=cancel).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ctk.CTkButton(btn_row, text="Créer", command=submit).grid(row=0, column=1, sticky="ew", padx=(6, 0))
        entry.bind("<Return>", submit)
        popup.bind("<Escape>", lambda e: cancel())

        popup.update_idletasks()
        px = self.winfo_toplevel().winfo_x() + (self.winfo_toplevel().winfo_width() - popup.winfo_width()) // 2
        py = self.winfo_toplevel().winfo_y() + (self.winfo_toplevel().winfo_height() - popup.winfo_height()) // 2
        popup.geometry(f"+{px}+{py}")

        popup.wait_window()
        return result["value"]

    def _create_folder(self):
        """Crée un nouveau dossier-numéro vide dans la sortie (ex: pour y déplacer des clips)."""
        if not self.output_dir or not self.output_dir.exists():
            self.status.configure(text="Charge d'abord un dossier de sortie.")
            return
        name = self._ask_folder_name()
        if not name:
            return
        name = name.strip()
        if not name or any(c in name for c in r'\/:*?"<>|'):
            messagebox.showerror("Nouveau dossier", "Nom invalide.")
            return
        dest = self.output_dir / name
        if dest.exists():
            self.status.configure(text=f"Le dossier « {name} » existe déjà.")
            self._rebuild_numbers()
            return
        try:
            dest.mkdir(parents=True)
        except Exception as exc:
            messagebox.showerror("Nouveau dossier", f"Création impossible : {exc}")
            return
        self.status.configure(text=f"Dossier « {name} » créé.")
        self._rebuild_numbers()

    def _delete_folder(self):
        """Supprime le dossier sélectionné s'il est vide de clips (utile après l'avoir vidé)."""
        folder = self.current_folder
        if not folder or not folder.exists():
            self.status.configure(text="Sélectionne d'abord un dossier — un numéro.")
            return
        if folder == self.output_dir or folder.name in (self.DOUBT, self.NORES):
            self.status.configure(text="Dossier protégé — racine technique.")
            return
        remaining = self._clips_in(folder)
        if remaining:
            self.status.configure(text=f"Vide-le d'abord : {len(remaining)} clip(s) encore dedans.")
            return
        if not messagebox.askyesno(
            "Supprimer le dossier",
            f"Supprimer définitivement le dossier « {folder.name} » ?\nCette action est irréversible.",
        ):
            return
        try:
            shutil.rmtree(folder)
        except Exception as exc:
            self.status.configure(text=f"Suppression impossible : {exc}")
            return
        self.status.configure(text=f"Dossier « {folder.name} » supprimé.")
        self.expanded.discard(folder)
        self.current_folder = None
        self.current_clip = None
        self._rebuild_numbers()
        for w in self.clips_list.winfo_children():
            w.destroy()
        self.clips_title.configure(text="Clips")
        self.preview.configure(image="", text="Sélectionne un clip")
        self.clip_name.configure(text="")

    # ── Actions fichiers ─────────────────────────────────────────────────
    def _sidecars(self, clip: Path):
        """Crop(s) .jpg à déplacer/supprimer avec le clip — matchés par code C\\d{4}."""
        m = re.search(r"C\d{4}", clip.name)
        if not m:
            return []
        code = m.group(0)
        return [f for f in clip.parent.iterdir()
                if f.is_file() and f.suffix.lower() == ".jpg" and code in f.name]

    def _move_clip(self):
        if not self.current_clip:
            self.status.configure(text="Sélectionne d'abord un clip.")
            return
        target = self.move_combo.get().strip()
        if not target:
            self.status.configure(text="Indique un numéro cible.")
            return
        dest = self.output_dir / target
        dest.mkdir(parents=True, exist_ok=True)
        try:
            for f in [self.current_clip] + self._sidecars(self.current_clip):
                shutil.move(str(f), str(dest / f.name))
        except Exception as exc:
            self.status.configure(text=f"Erreur déplacement : {exc}")
            return
        self.status.configure(text=f"Déplacé vers « {target} ».")
        self._rescan_keep_selection()

    def _delete_clip(self):
        if not self.current_clip:
            self.status.configure(text="Sélectionne d'abord un clip.")
            return
        if not messagebox.askyesno(
            "Supprimer le clip",
            f"Supprimer définitivement « {self.current_clip.name} » ?\nCette action est irréversible.",
        ):
            return
        try:
            for f in [self.current_clip] + self._sidecars(self.current_clip):
                f.unlink(missing_ok=True)
        except Exception as exc:
            self.status.configure(text=f"Erreur suppression : {exc}")
            return
        self.status.configure(text="Clip supprimé.")
        self._rescan_keep_selection()

    def _publish(self):
        # Lot 1.3 : branchera l'upload R2 + écriture Supabase une fois le cloud configuré.
        if not self.output_dir or not self.output_dir.exists():
            self.status.configure(text="Charge d'abord un dossier de sortie.")
            return
        n_clips = sum(len(self._clips_in(d)) for d in self.output_dir.iterdir()
                      if d.is_dir() and not d.name.startswith("_"))
        self.status.configure(
            text=f"Publication à venir (Lot 1.3). {n_clips} clips prêts dans les numéros propres. "
                 "Vide d'abord _A_VERIFIER et _SANS_RESULTAT.")


# ════════════════════════════════════════════════════════════════════════════
class HelpPage(ctk.CTkFrame):
    """Explique en clair comment fonctionne l'application."""

    SECTIONS = [
        ("🏁 En bref",
         "L'application trie automatiquement tes vidéos (ou photos) de rallye par "
         "numéro de voiture, te laisse vérifier et corriger le résultat, puis "
         "génère un montage titré. Tout se passe en local sur ton ordinateur : "
         "aucune vidéo n'est envoyée sur internet.\n\n"
         "Trois étapes, dans l'ordre : 1 · Classer → 2 · Vérifier → 3 · Montage. "
         "Chaque étape se retrouve dans le menu à gauche, exactement dans cet "
         "ordre."),

        ("1 · Classer — Vidéos ou Photos ?",
         "Tout en haut de la page, le sélecteur « 🎥 Vidéos / 📷 Photos » change "
         "ce que fait l'application :\n"
         "• 🎥 Vidéos : lit le numéro sur plusieurs images d'une même vidéo et "
         "garde le résultat le plus fiable (utile pour une voiture filmée "
         "plusieurs secondes).\n"
         "• 📷 Photos : une seule image à analyser par photo, pensé pour les "
         "photographes. Certains réglages propres à la vidéo (cadence d'analyse, "
         "multi-passages) disparaissent automatiquement dans ce mode."),

        ("1 · Classer — Entrées / sortie / modèle",
         "• Vidéos en entrée (ou Photos en entrée) : le dossier qui contient tes "
         "fichiers bruts, pas encore triés. Le bouton « … » ouvre l'explorateur "
         "de fichiers.\n"
         "• Dossier de sortie : où l'app va créer un sous-dossier par numéro de "
         "voiture trouvé.\n"
         "• Modèle : le modèle d'intelligence artificielle utilisé pour "
         "reconnaître les numéros (choisis-en un dans la liste ; le bouton ↻ "
         "rafraîchit la liste si tu viens d'ajouter un modèle)."),

        ("1 · Classer — Paramètres principaux",
         "• Images analysées / seconde : combien d'images par seconde de vidéo "
         "sont regardées. Plus haut = plus précis mais plus lent (0 = "
         "automatique, l'app choisit pour toi). Absent en mode Photos.\n"
         "• Ranger les vidéos : coche pour que chaque vidéo/photo soit "
         "effectivement copiée (ou déplacée) dans le dossier de son numéro. "
         "Décoche pour juste obtenir un résultat sans rien déplacer.\n"
         "• Déplacer au lieu de copier : si coché, le fichier original est "
         "déplacé (retiré du dossier d'entrée) plutôt que copié.\n"
         "• Reprendre si interrompu : si tu arrêtes le tri en cours de route ou "
         "que ça plante, relancer reprend exactement où ça s'était arrêté, sans "
         "retraiter ce qui est déjà fait."),

        ("1 · Classer — Liste des engagés",
         "Ce sous-bloc (séparé par une ligne, en bas de « Paramètres "
         "principaux ») sert à donner à l'app la liste officielle des numéros "
         "engagés sur l'épreuve, pour l'aider à mieux lire les numéros "
         "ambigus.\n"
         "• Liste des engagés… : charge un fichier (CSV, PDF ou texte) "
         "contenant les numéros. Une fois chargée, son nom s'affiche à côté du "
         "bouton.\n"
         "• Retirer : enlève la liste chargée (le tri se passe alors sans elle).\n"
         "• Mode strict : si coché, un numéro qui n'est PAS dans la liste est "
         "automatiquement considéré comme suspect (même si l'IA l'a bien lu) — "
         "à activer seulement si tu es sûr que la liste est complète et à jour."),

        ("1 · Classer — Paramètres avancés (repliable)",
         "Section technique, à ne toucher que si le tri par défaut n'est pas "
         "assez précis ou trop lent. Clique sur « ▸ Paramètres avancés » pour "
         "l'ouvrir.\n"
         "• Résolution YOLO : taille d'image utilisée pour détecter la voiture. "
         "Plus haut = mieux pour les voitures lointaines/petites, mais plus "
         "lent.\n"
         "• Crops lus / passage : combien d'images de la voiture sont "
         "analysées avant de décider du numéro. Plus haut = plus fiable mais "
         "plus lent.\n"
         "• Confiance YOLO min : en dessous de ce seuil, une détection de "
         "voiture est ignorée (évite les faux positifs).\n"
         "• Confiance OCR min : en dessous de ce seuil, une lecture de numéro "
         "est ignorée.\n"
         "• Netteté min : les images trop floues sont écartées avant lecture.\n"
         "• Frames mini fiable : nombre minimum d'images où le même numéro doit "
         "être vu pour être considéré comme fiable (sinon → _A_VERIFIER).\n"
         "• Préréglages Rapide / Équilibré / Précis : remplissent tous les "
         "champs ci-dessus d'un coup selon le compromis vitesse/précision "
         "voulu.\n"
         "• 🔍 Auto-détection : laisse l'app choisir les réglages selon la "
         "puissance de ton ordinateur (fait automatiquement au démarrage).\n"
         "• Arrêt anticipé : arrête l'analyse d'un passage dès qu'un numéro est "
         "lu avec une confiance très élevée, pour gagner du temps sur les cas "
         "évidents.\n"
         "• Variantes OCR réduites : accélère la lecture en testant moins de "
         "variantes d'image par crop (légère perte de précision possible).\n"
         "• Activer la détection OCR : mode alternatif de lecture, désactivé "
         "par défaut — laisse décoché sauf indication contraire.\n"
         "• Mode diagnostic : enregistre des informations techniques "
         "supplémentaires (utile uniquement pour déboguer un problème avec "
         "Maxime)."),

        ("1 · Classer — Multi-passages (repliable, vidéos uniquement)",
         "À utiliser quand une seule vidéo filme PLUSIEURS voitures qui passent "
         "l'une après l'autre devant une caméra fixe (ex : 2h de plan fixe sur "
         "un point de passage).\n"
         "• Activer le multi-passages : coché, l'app découpe la vidéo en "
         "plusieurs passages (un par voiture) au lieu de la traiter comme une "
         "seule voiture.\n"
         "• Écart entre passages (secondes) : durée de silence (aucune voiture "
         "visible) qui sépare deux passages différents.\n"
         "• Frames mini par passage : nombre minimum d'images nécessaires pour "
         "qu'un passage soit pris en compte (évite de créer un faux passage "
         "pour un mouvement parasite).\n"
         "• Marge des clips (secondes) : durée ajoutée avant/après chaque "
         "passage quand l'app découpe le clip correspondant."),

        ("1 · Classer — Review IA",
         "Une intelligence artificielle (Gemini) revérifie automatiquement les "
         "cas douteux après le tri, et corrige ceux qu'elle est sûre d'avoir "
         "mieux lus que l'OCR classique.\n"
         "• Lancer la review IA automatiquement après le tri : coche pour "
         "l'enchaîner directement à la fin du tri, sans action supplémentaire.\n"
         "• Modèle IA : choisis le modèle d'IA utilisé pour cette vérification. "
         "Inclus dans l'abonnement, aucune clé à configurer toi-même.\n"
         "Tu peux aussi la lancer plus tard, séparément, avec le bouton "
         "« 🤖 Lancer la review IA » à droite."),

        ("1 · Classer — Démarrer / pendant le tri",
         "• Démarrer le tri (ou Démarrer le tri photo) : lance le traitement "
         "avec les réglages ci-dessus.\n"
         "• Arrêter : interrompt le tri en cours (tu pourras reprendre plus "
         "tard grâce à « Reprendre si interrompu »).\n"
         "À droite : une barre de progression, un chronomètre, et un journal "
         "détaillé de ce que fait l'app en direct. Les boutons "
         "« 📂 Vérifier ce dossier » et « 🤖 Lancer la review IA » permettent "
         "d'enchaîner sans ressaisir le dossier de sortie.\n"
         "À la fin, une fenêtre récapitule le nombre de vidéos/photos classées "
         "avec succès, celles à vérifier manuellement, et propose d'ouvrir "
         "directement le dossier « à vérifier » s'il y en a."),

        ("2 · Vérifier — Charger un dossier",
         "• Charger un dossier… : ouvre n'importe quel dossier de sortie déjà "
         "trié.\n"
         "• Depuis le dernier tri : reprend directement le dossier utilisé lors "
         "du dernier passage sur la page Classer.\n"
         "• ↻ : rafraîchit l'affichage (utile si tu as modifié des fichiers "
         "depuis l'extérieur, dans l'explorateur par exemple)."),

        ("2 · Vérifier — Les 3 colonnes",
         "• Numéros (colonne de gauche) : liste tous les dossiers-numéros "
         "trouvés, y compris _A_VERIFIER et _SANS_RESULTAT. Clique sur un "
         "numéro pour voir ses clips. Le bouton « + Nouveau » crée un dossier "
         "vide pour un numéro qui n'existe pas encore (pratique avant d'y "
         "déplacer un clip mal classé).\n"
         "• Clips (colonne du milieu) : les vidéos/photos du numéro "
         "sélectionné.\n"
         "• Aperçu (colonne de droite) : image du clip sélectionné, avec les "
         "actions possibles dessous."),

        ("2 · Vérifier — Actions sur un clip",
         "• ▶ Ouvrir dans le lecteur : lance la vidéo dans ton lecteur "
         "habituel pour la regarder en entier.\n"
         "• Déplacer vers le numéro : liste déroulante (sélection uniquement, "
         "pas de saisie libre pour éviter les fautes de frappe) pour choisir "
         "le bon numéro, puis le bouton « Déplacer le clip » l'y range "
         "réellement.\n"
         "• Supprimer le clip : supprime définitivement le fichier "
         "sélectionné — une confirmation est demandée avant.\n"
         "• 🗑 Supprimer ce dossier vide : supprime un dossier-numéro devenu "
         "vide (par exemple après avoir déplacé tous ses clips ailleurs) — "
         "une confirmation est demandée avant, et l'app refuse si le dossier "
         "contient encore des clips."),

        ("3 · Montage — Import et informations",
         "• Importer un dossier : choisis un dossier-numéro (issu du tri) "
         "contenant les clips à assembler.\n"
         "• Rallye / Date / Pilote / Copilote / Monteur : ces champs "
         "remplissent la carte de présentation générée au début du montage.\n"
         "• Logo… : ajoute un logo (sponsor, écurie...) affiché sur cette "
         "carte de présentation."),

        ("3 · Montage — Réordonner et découper",
         "La liste des clips à gauche se réordonne avec les flèches ▲ ▼ sur "
         "chaque ligne — c'est l'ordre dans lequel les clips apparaîtront dans "
         "le montage final.\n"
         "• Aperçu du clip sélectionné + Rafraîchir l'aperçu : montre le début "
         "et la fin du clip actuellement sélectionné.\n"
         "• Marge avant/après (s) : durée ajoutée avant et après le passage "
         "détecté de la voiture dans chaque clip.\n"
         "• Intro max (s) : durée maximale de la carte de présentation en "
         "début de montage.\n"
         "• Générer le montage : lance l'export final (découpe automatique de "
         "chaque clip, carte d'intro, normalisation vidéo, assemblage)."),

        ("💡 Conseils",
         "• Sur Mac, le GPU (MPS) accélère fortement le tri, c'est automatique, "
         "rien à activer.\n"
         "• Voitures lointaines ou petites à l'image : augmente la Résolution "
         "YOLO dans les paramètres avancés de Classer.\n"
         "• Lance d'abord un petit dossier de test (quelques vidéos) pour "
         "juger la vitesse et la précision avant de traiter un dossier "
         "complet.\n"
         "• En cas de doute sur un numéro, laisse l'app le classer dans "
         "_A_VERIFIER plutôt que de forcer un mauvais résultat — corrige-le "
         "ensuite dans l'étape Vérifier."),
    ]

    def __init__(self, master):
        super().__init__(master, fg_color="transparent")
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(self, text="Aide", font=F_TITLE).grid(
            row=0, column=0, sticky="w", padx=4, pady=(0, 12))
        body = ctk.CTkScrollableFrame(self)
        body.grid(row=1, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=1)
        for i, (title, text) in enumerate(self.SECTIONS):
            card = ctk.CTkFrame(body, fg_color=("gray92", "gray17"))
            card.grid(row=i, column=0, sticky="ew", padx=4, pady=6)
            card.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(card, text=title, font=F_SECTION, anchor="w").grid(
                row=0, column=0, sticky="w", padx=14, pady=(10, 2))
            ctk.CTkLabel(card, text=text, justify="left", anchor="w",
                        wraplength=820, text_color=("gray20", "gray80")).grid(
                row=1, column=0, sticky="w", padx=14, pady=(0, 12))


# ════════════════════════════════════════════════════════════════════════════
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Adrille Rallye — Classificateur")
        self.geometry("1180x760")
        self.minsize(1000, 660)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        if LICENSE_REQUIRED:
            self.license = licensing.load()
            self.auth_view = self._build_auth_view()
            self.app_view = self._build_app_view()
            self._render()
        else:
            # Edition libre (LICENSE_REQUIRED = False, figee a la
            # compilation) : pas de connexion, pas de restriction de
            # fonctionnalites, on va direct a l'appli.
            self.license = None
            self.app_view = self._build_app_view()
            self.show("classify")

    # ── Aiguillage connexion / application ──────────────────────────
    def _render(self):
        if self.license.is_valid():
            self.auth_view.grid_remove()
            self.app_view.grid()
            self._refresh_account()
            self._apply_license()
            self.show("classify")
        else:
            self.app_view.grid_remove()
            self.auth_view.grid()
            self.after(120, self.login_email.focus)

    # ── Vue CONNEXION (plein écran, plus de modale) ─────────────────
    def _build_auth_view(self):
        view = ctk.CTkFrame(self, fg_color=("gray94", "gray10"))
        view.grid(row=0, column=0, sticky="nsew")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(0, weight=1)

        card = ctk.CTkFrame(view, corner_radius=18, width=440, height=470)
        card.grid(row=0, column=0)
        card.grid_propagate(False)
        card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(card, text="🏁", font=("Segoe UI", 46)).grid(row=0, column=0, pady=(38, 0))
        ctk.CTkLabel(card, text="Adrille Rallye", font=F_TITLE).grid(row=1, column=0, pady=(2, 0))
        ctk.CTkLabel(card, text="Tri automatique de vidéos de rallye",
                     text_color="gray").grid(row=2, column=0, pady=(2, 22))
        self.login_email = ctk.CTkEntry(card, width=320, height=42, placeholder_text="Email")
        self.login_email.grid(row=3, column=0, pady=7)
        self.login_pwd = ctk.CTkEntry(card, width=320, height=42, show="•",
                                      placeholder_text="Mot de passe")
        self.login_pwd.grid(row=4, column=0, pady=7)
        self.login_status = ctk.CTkLabel(card, text="", text_color="#d9534f",
                                         wraplength=380, justify="center")
        self.login_status.grid(row=5, column=0, pady=(8, 0), padx=20)
        self.login_btn = ctk.CTkButton(card, text="Se connecter", width=320, height=44,
                                       font=("Segoe UI", 14, "bold"), command=self._do_login)
        self.login_btn.grid(row=6, column=0, pady=(8, 8))
        hint = ("Mode démo : n'importe quel identifiant fonctionne."
                if licensing._mode() == "mock" else "")
        ctk.CTkLabel(card, text=hint, text_color="gray",
                     font=("Segoe UI", 11)).grid(row=7, column=0)
        self.login_pwd.bind("<Return>", lambda _e: self._do_login())
        return view

    def _do_login(self):
        self.login_status.configure(text="Connexion…", text_color="gray")
        self.login_btn.configure(state="disabled")
        self.update_idletasks()
        try:
            lic = licensing.login(self.login_email.get(), self.login_pwd.get())
        except licensing.LoginError as exc:
            self.login_status.configure(text=str(exc), text_color="#d9534f")
            self.login_btn.configure(state="normal")
            return
        except Exception as exc:
            self.login_status.configure(text=f"Erreur : {exc}", text_color="#d9534f")
            self.login_btn.configure(state="normal")
            return
        self.license = lic
        self.login_pwd.delete(0, "end")
        self.login_status.configure(text="")
        self.login_btn.configure(state="normal")
        self._render()

    # ── Vue APPLICATION (sidebar + pages) ───────────────────────────
    def _build_app_view(self):
        view = ctk.CTkFrame(self, fg_color="transparent")
        view.grid(row=0, column=0, sticky="nsew")
        view.grid_columnconfigure(1, weight=1)
        view.grid_rowconfigure(0, weight=1)

        sidebar = ctk.CTkFrame(view, width=224, corner_radius=0)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)
        sidebar.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(sidebar, text="🏁  Adrille", font=F_TITLE).grid(
            row=0, column=0, padx=20, pady=(24, 18), sticky="w")
        self.nav_classify = self._nav_button(sidebar, 1, "  Classer", "classify")
        self.nav_review = self._nav_button(sidebar, 2, "  Vérifier", "review")
        self.nav_montage = self._nav_button(sidebar, 3, "  Montage", "montage")
        self.nav_help = self._nav_button(sidebar, 4, "  Aide", "help")

        if LICENSE_REQUIRED:
            sidebar.grid_rowconfigure(5, weight=1)  # espace élastique

            # Espace utilisateur
            user = ctk.CTkFrame(sidebar, corner_radius=12)
            user.grid(row=6, column=0, padx=12, pady=(0, 8), sticky="ew")
            user.grid_columnconfigure(1, weight=1)
            self.user_avatar = ctk.CTkLabel(user, text="", width=42, height=42, corner_radius=21,
                                            fg_color=BRAND_RED, text_color="white",
                                            font=("Segoe UI", 16, "bold"))
            self.user_avatar.grid(row=0, column=0, rowspan=2, padx=10, pady=10)
            self.user_name = ctk.CTkLabel(user, text="", anchor="w", font=("Segoe UI", 12, "bold"))
            self.user_name.grid(row=0, column=1, sticky="sw", padx=(0, 10))
            self.user_plan = ctk.CTkLabel(user, text="", anchor="w", text_color="gray",
                                          font=("Segoe UI", 10))
            self.user_plan.grid(row=1, column=1, sticky="nw", padx=(0, 10))

            self.logout_btn = ctk.CTkButton(sidebar, text="Se déconnecter", height=30,
                                            fg_color="transparent", border_width=1,
                                            border_color=("gray70", "gray40"),
                                            text_color=("gray20", "gray85"),
                                            hover_color=MUTED_HOVER, command=self._logout)
            self.logout_btn.grid(row=7, column=0, padx=12, pady=(0, 12), sticky="ew")
            appearance_row = 8
        else:
            # Pas de compte a afficher (edition libre) : l'espace elastique
            # pousse directement le bloc Apparence en bas de la sidebar.
            sidebar.grid_rowconfigure(4, weight=1)
            appearance_row = 5

        # Apparence : switch moderne à icônes clair / sombre / système
        appearance = ctk.CTkFrame(sidebar, fg_color="transparent")
        appearance.grid(row=appearance_row, column=0, padx=12, pady=(0, 18), sticky="ew")
        appearance.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(appearance, text="Apparence", text_color="gray",
                     font=("Segoe UI", 11)).grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.theme = ctk.CTkSegmentedButton(appearance, values=["☀", "🌙", "🖥"],
                                            command=self._set_theme)
        self.theme.set("🌙")
        self.theme.grid(row=1, column=0, sticky="ew")

        # Pages
        container = ctk.CTkFrame(view, fg_color="transparent")
        container.grid(row=0, column=1, sticky="nsew", padx=20, pady=20)
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(0, weight=1)
        classify = ClassifyPage(container)
        self.pages = {
            "classify": classify,
            "review": ReviewPage(container, classify_page=classify),
            "montage": MontagePage(container),
            "help": HelpPage(container),
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")
        return view

    def _nav_button(self, sidebar, row, text, name):
        btn = ctk.CTkButton(sidebar, text=text, anchor="w", height=38,
                            fg_color="transparent", text_color=("gray10", "gray90"),
                            hover_color=MUTED_HOVER, command=lambda: self.show(name))
        btn.grid(row=row, column=0, padx=12, pady=4, sticky="ew")
        return btn

    # ── Compte / licence ────────────────────────────────────────────
    def _refresh_account(self):
        lic = self.license
        self.user_avatar.configure(text=(lic.email[:1].upper() or "?"))
        self.user_name.configure(text=lic.email or "—")
        self.user_plan.configure(
            text=f"{lic.plan} · {lic.days_left()} j" if lic.is_valid() else "—")

    def _apply_license(self):
        """Verrouille les fonctions selon les features de la licence."""
        can_montage = self.license.has("montage")
        self.nav_montage.configure(
            state="normal" if can_montage else "disabled",
            text="  Montage" if can_montage else "  🔒 Montage")

    def _logout(self):
        licensing.logout()
        self.license = licensing.License()
        self._render()

    def show(self, name):
        self.pages[name].tkraise()
        for key, btn in (("classify", self.nav_classify),
                         ("review", self.nav_review),
                         ("montage", self.nav_montage),
                         ("help", self.nav_help)):
            if str(btn.cget("state")) == "disabled":
                continue
            btn.configure(fg_color=BRAND_RED if key == name else "transparent")

    def _set_theme(self, value):
        ctk.set_appearance_mode({"☀": "light", "🌙": "dark", "🖥": "system"}[value])


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
