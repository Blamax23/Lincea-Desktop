"""Page Trier, cote Python : reglages -> parametres du moteur, lancement du
tri (ou de la review IA) dans un thread, evenements relus par l'interface.

Aucune dependance a pywebview : testable seul. Reprend a l'identique la
logique de classifier/src/pages/classify.py (ClassifyPage.start), pour que
les deux interfaces trient exactement de la meme facon.
"""
import json
import os
import queue
import re
import shutil
import threading
import time
from pathlib import Path

from app_common import (MODELS_DIR, CACHE_DIR, PRESETS, human_duration,
                        load_timing_stats, save_timing_stats, _BASE_SEC, _OCR_FACTOR)
from log_setup import get_logger

from . import reports
from .awake import Awake

log = get_logger("desktop")

OCR_KEY = "server"   # seul OCR propose (comme dans l'app actuelle)
SETTINGS_FILE = CACHE_DIR / "lincea_desktop.json"

# Champs avances : (type, defaut). Memes defauts que l'app actuelle.
ADVANCED = {
    "yolo_imgsz": (int, "960"),
    "top_k_candidates": (int, "30"),
    "yolo_conf": (float, "0.20"),
    "ocr_min_confidence": (float, "0.20"),
    "sharpness_min": (float, "15"),
    "min_distinct_frames": (int, "2"),
}

DEFAULT_SETTINGS = {
    "mode": "video",
    "input_dir": "", "output_dir": "", "model_file": "",
    "target_fps": "0", "video_output": True, "move": False, "resume": True,
    "startlist_path": "", "startlist_name": "", "startlist_strict": False,
    "adv": {k: d for k, (_t, d) in ADVANCED.items()},
    "early_accept": False, "fast_variants": False, "enable_detection": False, "debug": False,
    # Videos analysees en meme temps : "auto" (le moteur decide selon le processeur et la
    # memoire) ou "1" a "4".
    "workers": "auto",
    "multi_passage": False, "passage_gap": "2.0", "passage_min_frames": "2",
    "video_margin": "5.0",
    "review_after": False, "review_model": "",
    # Lecteur de Verifier : son actif d'office, dernier volume choisi.
    "video_muted": False, "video_volume": 1.0,
    # Visites guidees deja vues (une par page) : relancables avec « ? ».
    "tours_seen": {},
    # Page Monter : ce qui ne change pas d'un numero a l'autre.
    "montage": {"rallye": "", "date": "", "monteur": "", "logo": "", "logo_name": "",
                "margin_before": "2", "margin_after": "2", "intro_max": "7",
                # Coupes reglees a la main, clip par clip (sinon : marges avant / apres).
                "manual": False,
                # Coupe sur la presence de la voiture (modele COCO), pas seulement sur la lecture du numero
                # (active par defaut : mesure sur 40 clips, 32 -> 34 coupes parfaites).
                "car_cut": True,
                # « rapide » : video copiee (qualite d'origine, fichier lourd) ;
                # « compact » : reencodee en 1080p 50 i/s, fondus enchaines et logo fixe (plus long, 3 a 5 x plus leger).
                "mode": "rapide"},
}


# ── Reglages persistants ─────────────────────────────────────────────────────
def load_settings() -> dict:
    s = json.loads(json.dumps(DEFAULT_SETTINGS))
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            for k, v in saved.items():
                if k not in s:
                    continue
                s[k] = {**s[k], **v} if isinstance(s[k], dict) and isinstance(v, dict) else v
        # Anciens reglages : une seule marge avant / apres -> les deux nouvelles.
        old = (saved.get("montage") or {}) if isinstance(saved, dict) else {}
        if "margin" in old and "margin_before" not in old:
            s["montage"]["margin_before"] = s["montage"]["margin_after"] = str(old["margin"])
        s["montage"].pop("margin", None)
    except FileNotFoundError:
        pass
    except Exception:
        log.exception("Reglages illisibles (%s) - valeurs par defaut", SETTINGS_FILE)
    return s


def save_settings(settings: dict) -> None:
    try:
        clean = {k: settings[k] for k in DEFAULT_SETTINGS if k in settings}
        SETTINGS_FILE.write_text(json.dumps(clean, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
    except Exception:
        log.exception("Echec ecriture des reglages (%s)", SETTINGS_FILE)


# ── Parallelisme ─────────────────────────────────────────────────────────────
WORKERS_CHOICES = ("1", "2", "3", "4")
_UNSET = object()
_workers_env_before = _UNSET


def apply_workers(value) -> None:
    """Regle le nombre de videos analysees en meme temps pour le prochain tri.

    Le moteur lit RALLYE_WORKERS (voir sort_workers.worker_count) : une valeur
    "1" a "4" la force ; "auto" (ou toute autre valeur) rend la main au moteur,
    ou a la valeur imposee de l'exterieur avant le lancement de l'application."""
    global _workers_env_before
    if _workers_env_before is _UNSET:
        _workers_env_before = os.environ.get("RALLYE_WORKERS")
    choice = str(value or "auto").strip()
    if choice in WORKERS_CHOICES:
        os.environ["RALLYE_WORKERS"] = choice
    elif _workers_env_before is None:
        os.environ.pop("RALLYE_WORKERS", None)
    else:
        os.environ["RALLYE_WORKERS"] = _workers_env_before


# ── Modeles ──────────────────────────────────────────────────────────────────
def pretty_model_name(filename: str) -> str:
    """'apex-2.pt' -> 'Apex 2'."""
    stem = Path(filename).stem
    return " ".join(w.capitalize() for w in re.split(r"[-_\s]+", stem) if w)


def list_models() -> list:
    return [{"file": m.name, "label": pretty_model_name(m.name)}
            for m in sorted(MODELS_DIR.glob("*.pt"))]


# ── Reglages -> parametres du moteur ─────────────────────────────────────────
def _num(value, caster, default):
    try:
        return caster(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return caster(default)


def build_params(s: dict):
    """Renvoie (media_mode, model_path, params) ou leve ValueError (message
    affichable). Meme traduction que ClassifyPage.start()."""
    input_dir = Path(s.get("input_dir") or "")
    output_dir = str(s.get("output_dir") or "").strip()
    if not s.get("input_dir") or not input_dir.is_dir():
        raise ValueError("Dossier d'entrée introuvable.")
    if not output_dir:
        raise ValueError("Choisis un dossier de sortie.")
    model = MODELS_DIR / (s.get("model_file") or "")
    if not s.get("model_file") or not model.is_file():
        raise ValueError("Aucun modèle sélectionné.")

    adv_in = s.get("adv") or {}
    adv = {k: _num(adv_in.get(k, d), t, d) for k, (t, d) in ADVANCED.items()}
    photo = s.get("mode") == "photo"
    common = {
        "resume": bool(s.get("resume")),
        "startlist_path": s.get("startlist_path") or None,
        "startlist_strict": bool(s.get("startlist_strict")),
        "ocr_choice": OCR_KEY,
        "early_accept": bool(s.get("early_accept")),
        "fast_variants": bool(s.get("fast_variants")),
        "recognition_only": not s.get("enable_detection"),
        "debug": bool(s.get("debug")),
    }
    if photo:
        params = {**common, "move_photo": bool(s.get("move")),
                  "yolo_imgsz": adv["yolo_imgsz"], "top_k_candidates": adv["top_k_candidates"],
                  "yolo_conf": adv["yolo_conf"], "ocr_min_confidence": adv["ocr_min_confidence"],
                  "sharpness_min": adv["sharpness_min"]}
    else:
        params = {**common,
                  # Cadence et rangement ne sont plus des reglages : cadence
                  # automatique, et les videos sont toujours rangees.
                  "frame_step": 3,
                  "target_analyze_fps": 0.0,
                  "passage_gap_seconds": _num(s.get("passage_gap"), float, "2.0"),
                  "min_passage_distinct_frames": _num(s.get("passage_min_frames"), int, "2"),
                  "multi_passage": bool(s.get("multi_passage")),
                  "video_output": True,
                  "video_margin_seconds": _num(s.get("video_margin"), float, "5.0"),
                  "move_video": bool(s.get("move")),
                  **adv}
    return ("photo" if photo else "video"), str(model), params


# ── Estimation du temps (meme calcul que l'app actuelle) ─────────────────────
def run_signature(gpu: str, imgsz: int) -> str:
    return f"{gpu}|{OCR_KEY}|{imgsz}"


def estimate(gpu: str, imgsz, mode: str) -> str:
    imgsz = _num(imgsz, int, "512")
    stats = load_timing_stats().get(run_signature(gpu, imgsz))
    if stats and stats.get("n", 0) >= 1:
        sec, source = stats["avg"], "mesuré"
    else:
        sec = _BASE_SEC.get(gpu, 8.0) * _OCR_FACTOR.get(OCR_KEY, 1.0) * (imgsz / 512.0) ** 1.3
        source = "estimé"
    unit = "photo" if mode == "photo" else "vidéo"
    return f"≈ {human_duration(sec)} par {unit} ({source})"


def count_media(folder: str, mode: str, limit: int = 100_000):
    """Nombre de videos (ou photos) a trier dans `folder` (sous-dossiers
    compris, fichiers caches exclus) ; None si le dossier n'existe pas."""
    from rallye_common import PHOTO_EXTENSIONS, VIDEO_EXTENSIONS
    root = Path(folder or "")
    if not folder or not root.is_dir():
        return None
    ext = PHOTO_EXTENSIONS if mode == "photo" else VIDEO_EXTENSIONS
    n = 0
    for p in root.rglob("*"):
        if p.suffix.lower() in ext and not p.name.startswith(".") and p.is_file():
            n += 1
            if n >= limit:
                break
    return n


def preset_values(name: str) -> dict:
    return dict(PRESETS.get(name, {}))


# ── Liste des engages ────────────────────────────────────────────────────────
def import_startlist(path: str) -> dict:
    """Copie (ou extrait d'un PDF) la liste dans le cache. Renvoie
    {"path", "name", "count"} ou {"error"}."""
    src = Path(path)
    dest = CACHE_DIR / "startlist.csv"
    if src.suffix.lower() == ".pdf":
        try:
            from startlist_parser import extract_pdf
            rows = extract_pdf(src)
        except Exception as exc:
            log.exception("Lecture du PDF %s impossible", src)
            return {"error": f"PDF illisible : {exc}"}
        if not rows:
            return {"error": "Aucun numéro trouvé dans ce PDF."}
        dest.write_text("\n".join(r["numero"] for r in rows) + "\n", encoding="utf-8")
    else:
        shutil.copy(src, dest)
    from rallye_common import load_startlist
    return {"path": str(dest), "name": src.name, "count": len(load_startlist(str(dest)) or [])}


def has_ai_key() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))


# ── Execution ────────────────────────────────────────────────────────────────
class Job:
    """Un tri (ou une review IA seule) en cours. Les evenements du moteur
    s'accumulent dans une file que l'interface relit (poll), ~5 fois/s."""

    def __init__(self, kind: str):
        self.kind = kind
        self.events: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.started = time.monotonic()
        self.running = True
        self.output_dir = None
        # Contexte technique joint a une remontee d'erreur (jamais de chemin).
        self.context = {"step": kind}
        self._keep_awake = Awake(f"Lincea : {kind} en cours")   # veille et App Nap

    def emit(self, event: dict):
        if event.get("type") == "video_start" and event.get("video_name"):
            self.context["file"] = Path(str(event["video_name"])).name   # fichier en cours (nom seul)
        # Aller-retour JSON : l'interface ne recoit que des types simples.
        self.events.put(json.loads(json.dumps(event, default=str)))

    def drain(self, limit=500) -> list:
        out = []
        while len(out) < limit:
            try:
                out.append(self.events.get_nowait())
            except queue.Empty:
                break
        return out

    def stop(self):
        self.stop_event.set()

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def _run(self, target):
        self._keep_awake.start()

        def worker():
            try:
                target()
            except Exception as exc:
                log.exception("Traitement interrompu par une erreur")
                reports.capture(exc, kind="error", context=self.context)
                self.emit({"type": "fatal", "error": str(exc)})
            finally:
                self._keep_awake.stop()
                self.emit({"type": "all_done"})   # avant running=False : l'UI le recoit toujours
                self.running = False

        threading.Thread(target=worker, daemon=True).start()


def start_sort(settings: dict, gpu: str, ram_gb=None) -> Job:
    """Lance le tri. Leve ValueError si les reglages sont incomplets."""
    media_mode, model_path, params = build_params(settings)
    out = Path(settings["output_dir"])
    review = bool(settings.get("review_after"))
    review_model = settings.get("review_model") or ""
    sig = run_signature(gpu, params.get("yolo_imgsz", 512))
    job = Job("tri")
    job.output_dir = str(out)
    job.context.update(run_context(settings, gpu, ram_gb))

    def on_event(e):
        job.emit(e)
        if e.get("type") == "finished":
            _record_timing(sig, e.get("summary") or {})

    def target():
        out.mkdir(parents=True, exist_ok=True)
        apply_workers(settings.get("workers"))
        if review and not has_ai_key():
            job.emit({"type": "info", "message": "Attention : review IA cochée mais aucune clé "
                                                 "IA configurée — la review sera ignorée."})
        from engine_router import run_pipeline_for_model  # lourd (YOLO, Paddle) : a la demande
        run_pipeline_for_model(input_dir=settings["input_dir"], output_dir=str(out),
                               model_path=model_path, on_event=on_event,
                               stop_event=job.stop_event, media_mode=media_mode, **params)
        if review and has_ai_key() and not job.stop_event.is_set():
            job.emit({"type": "info", "message": "──────  Review IA  ──────"})
            _run_review(job, out, review_model, settings.get("startlist_path"))

    job._run(target)
    return job


def preset_name(adv: dict) -> str:
    """Preregalge correspondant aux parametres avances, ou « Personnalisé »."""
    for name, values in PRESETS.items():
        if all(str((adv or {}).get(k, "")).strip() == str(v) for k, v in values.items()):
            return name
    return "Personnalisé"


def run_context(settings: dict, gpu: str, ram_gb=None) -> dict:
    """Contexte d'une remontee d'erreur pendant un tri : valeurs simples, avec
    les cles que le site affiche en clair (mode, videos/photos, preset, gpu,
    model, ocr, os, ram) ; jamais les dossiers ni la liste des engages."""
    from . import site_api
    mode = "photo" if settings.get("mode") == "photo" else "video"
    adv = settings.get("adv") or {}
    ctx = {
        "mode": mode,
        "videos" if mode == "video" else "photos":
            count_media(settings.get("input_dir") or "", mode),
        "preset": preset_name(adv),
        "gpu": gpu,
        "model": settings.get("model_file") or "",
        "ocr": OCR_KEY,
        "os": site_api.platform_label(),
        "ram": f"{ram_gb} Go" if ram_gb else None,
        "resolution": _num(adv.get("yolo_imgsz"), int, ADVANCED["yolo_imgsz"][1]),
        "multi_passage": bool(settings.get("multi_passage")),
        "startlist": bool(settings.get("startlist_path")),
        "startlist_strict": bool(settings.get("startlist_strict")),
        "move": bool(settings.get("move")),
        "resume": bool(settings.get("resume")),
        "early_accept": bool(settings.get("early_accept")),
        "fast_variants": bool(settings.get("fast_variants")),
        "review_after": bool(settings.get("review_after")),
    }
    return {k: v for k, v in ctx.items() if v is not None}


def start_review(settings: dict) -> Job:
    out = Path(settings.get("output_dir") or "")
    if not settings.get("output_dir") or not out.is_dir():
        raise ValueError("Dossier de sortie introuvable.")
    if not has_ai_key():
        raise ValueError("Review IA indisponible : aucune clé IA configurée "
                         "(fournie par l'abonnement).")
    job = Job("review")
    job.output_dir = str(out)
    job.context.update({"model": settings.get("review_model") or "", "mode": settings.get("mode") or "video"})
    job._run(lambda: _run_review(job, out, settings.get("review_model") or "",
                                 settings.get("startlist_path")))
    return job


def _run_review(job, out, model_name, startlist_path):
    import ai_models
    from rallye_common import load_startlist
    from review_ai import review_output
    os.environ["GEMINI_MODEL"] = ai_models.id_for(model_name or ai_models.default_name())
    try:
        review_output(str(out), on_event=job.emit, stop_event=job.stop_event, workers=4,
                      startlist=load_startlist(startlist_path or ""))
    except Exception as exc:
        job.emit({"type": "info", "message": f"Review IA échouée : {exc}"})


def _record_timing(sig: str, summary: dict):
    """Auto-calibration de l'estimation : seuls les medias reellement analyses
    comptent (ceux sautes a la reprise prennent ~0 s)."""
    n = int(summary.get("processed", 0))
    if n <= 0:
        return
    stats = load_timing_stats()
    st = stats.get(sig, {"avg": 0.0, "n": 0})
    total_n = st["n"] + n
    st["avg"] = (st["avg"] * st["n"] + float(summary.get("elapsed_seconds", 0))) / total_n
    st["n"] = total_n
    stats[sig] = st
    save_timing_stats(stats)
