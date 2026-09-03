"""Monteur vidéo automatique.

Pour chaque dossier de numéro produit par le moteur (ex: Organized/72/),
assemble toutes les vidéos/clips de ce numéro en un seul montage:
    Organized/_MONTAGES/72.mp4

Première version: concaténation simple via ffmpeg (copie de flux, ré-encodage
en secours). Les transitions, titres et musique viendront plus tard — la
structure est prête pour ça (voir build_montage_for_number).
"""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Optional, List, Dict
from threading import Event

from fftools import FFMPEG, ffmpeg_available
from log_setup import get_logger

log = get_logger("montage")

VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".wmv", ".mpg", ".mpeg", ".mts", ".m2ts", ".ts"}
MONTAGES_FOLDER = "_MONTAGES"

# Format cible du montage titré (uniformise tous les segments pour un concat propre)
TARGET_W, TARGET_H, TARGET_FPS = 1920, 1080, 30
_SCALE_PAD_VF = (
    f"scale={TARGET_W}:{TARGET_H}:force_original_aspect_ratio=decrease,"
    f"pad={TARGET_W}:{TARGET_H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={TARGET_FPS}"
)

_FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def get_video_duration(path: str) -> float:
    """Durée d'une vidéo en secondes (via opencv)."""
    try:
        import cv2
        cap = cv2.VideoCapture(str(path))
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        cap.release()
        return float(frames / fps) if fps else 0.0
    except Exception:
        return 0.0


def _load_font(size: int):
    from PIL import ImageFont
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _list_number_folders(output_path: Path, include_doubt: bool):
    """Dossiers de numéros (on ignore les dossiers techniques commençant par '_')."""
    folders = [d for d in output_path.iterdir() if d.is_dir() and not d.name.startswith("_")]
    if include_doubt:
        doubt = output_path / "_A_VERIFIER"
        if doubt.exists():
            folders += [d for d in doubt.iterdir() if d.is_dir()]
    return sorted(folders, key=lambda d: d.name)


def _gather_clips(folder: Path):
    return sorted(
        [f for f in folder.iterdir()
         if f.is_file() and f.suffix.lower() in VIDEO_EXTENSIONS and not f.name.startswith("_")],
        key=lambda f: f.name,
    )


def build_montage_for_number(clips, out_path: Path, reencode: bool = False) -> bool:
    """Concatène une liste de clips en un seul fichier via ffmpeg.

    reencode=False : copie de flux (rapide, exige des codecs compatibles).
    reencode=True  : ré-encode (robuste, plus lent). Repli automatique si la copie échoue.
    """
    if not clips:
        return False
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Fichier liste pour le démuxeur concat de ffmpeg
    list_file = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as lf:
            list_file = lf.name
            for clip in clips:
                # as_posix() -> slashes (Windows: \ mal interprété par le concat ffmpeg)
                safe = clip.resolve().as_posix().replace("'", "'\\''")
                lf.write(f"file '{safe}'\n")

        if not reencode:
            copy_cmd = [
                FFMPEG, "-y", "-f", "concat", "-safe", "0",
                "-i", list_file, "-c", "copy", str(out_path),
            ]
            if subprocess.run(copy_cmd, capture_output=True).returncode == 0 and out_path.exists():
                return True

        reencode_cmd = [
            FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", list_file,
            "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", str(out_path),
        ]
        return subprocess.run(reencode_cmd, capture_output=True).returncode == 0 and out_path.exists()
    finally:
        if list_file and os.path.exists(list_file):
            os.remove(list_file)


def build_all_montages(
    output_dir: str,
    reencode: bool = False,
    include_doubt: bool = False,
    on_event: Optional[Callable[[dict], None]] = None,
    stop_event: Optional[Event] = None,
) -> dict:
    """Génère un montage par numéro présent dans output_dir."""
    output_path = Path(output_dir)

    def emit(event_type: str, **payload) -> None:
        if on_event is not None:
            on_event({"type": event_type, **payload})

    result = {"made": 0, "skipped": 0, "failed": 0, "stopped": False}

    if not ffmpeg_available():
        emit("montage_error", message="ffmpeg introuvable: montage impossible.")
        return result
    if not output_path.exists():
        emit("montage_error", message=f"Dossier de sortie introuvable: {output_path}")
        return result

    number_folders = _list_number_folders(output_path, include_doubt)
    montages_dir = output_path / MONTAGES_FOLDER
    emit("montage_scan", total_numbers=len(number_folders))

    for folder in number_folders:
        if stop_event is not None and stop_event.is_set():
            result["stopped"] = True
            emit("montage_stopped", message="Arret demande pendant le montage")
            break

        clips = _gather_clips(folder)
        if len(clips) < 2:
            # 0 ou 1 vidéo: rien à monter
            result["skipped"] += 1
            emit("montage_skip", number=folder.name, count=len(clips))
            continue

        out_path = montages_dir / f"{folder.name}.mp4"
        emit("montage_start", number=folder.name, count=len(clips))
        ok = build_montage_for_number(clips, out_path, reencode=reencode)
        if ok:
            result["made"] += 1
            emit("montage_done", number=folder.name, count=len(clips), output=str(out_path))
        else:
            result["failed"] += 1
            emit("montage_failed", number=folder.name, count=len(clips))

    emit("montages_finished", result=result)
    return result


# ── Montage titré (avec carte d'intro générée depuis les infos) ────────────────
def make_intro_image(metadata: Dict[str, str], out_png: Path, dark: bool = True) -> bool:
    """Génère la carte de présentation (titre, pilote, copilote, date, logo)."""
    from PIL import Image, ImageDraw

    bg = (16, 18, 22) if dark else (245, 246, 248)
    fg = (240, 240, 245) if dark else (20, 22, 26)
    accent = (90, 160, 255)

    img = Image.new("RGB", (TARGET_W, TARGET_H), bg)
    draw = ImageDraw.Draw(img)

    cy = 280
    # Logo (optionnel) centré en haut
    logo_path = metadata.get("logo") or ""
    if logo_path and os.path.exists(logo_path):
        try:
            logo = Image.open(logo_path).convert("RGBA")
            ratio = min(360 / logo.width, 360 / logo.height)
            logo = logo.resize((max(1, int(logo.width * ratio)), max(1, int(logo.height * ratio))))
            img.paste(logo, ((TARGET_W - logo.width) // 2, 90), logo)
            cy = 90 + logo.height + 60
        except Exception:
            pass

    def centered(text, y, font, color):
        if not text:
            return y
        w = draw.textlength(text, font=font)
        draw.text(((TARGET_W - w) / 2, y), text, font=font, fill=color)
        return y + font.size + 24

    f_title = _load_font(96)
    f_sub = _load_font(54)
    f_small = _load_font(40)

    cy = centered(metadata.get("rallye", ""), cy, f_title, accent)
    cy = centered(metadata.get("date", ""), cy, f_small, fg)
    cy += 30
    pilote = metadata.get("pilote", "")
    copilote = metadata.get("copilote", "")
    if pilote:
        cy = centered(f"Pilote : {pilote}", cy, f_sub, fg)
    if copilote:
        cy = centered(f"Copilote : {copilote}", cy, f_sub, fg)

    monteur = metadata.get("monteur", "")
    if monteur:
        w = draw.textlength(f"Montage : {monteur}", font=f_small)
        draw.text(((TARGET_W - w) / 2, TARGET_H - 110), f"Montage : {monteur}", font=f_small, fill=fg)

    try:
        img.save(str(out_png))
        return True
    except Exception:
        return False


def _make_intro_clip(intro_png: Path, out_path: Path, duration: float) -> bool:
    cmd = [
        FFMPEG, "-y", "-loop", "1", "-t", f"{duration:.2f}", "-i", str(intro_png),
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-vf", f"scale={TARGET_W}:{TARGET_H},setsar=1,fps={TARGET_FPS}",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest", str(out_path),
    ]
    return subprocess.run(cmd, capture_output=True).returncode == 0 and out_path.exists()


def _normalize_segment(src: str, start: float, end: float, out_path: Path) -> bool:
    """Découpe [start;end] et uniformise au format cible (avec audio d'origine, sinon silence)."""
    duration = max(0.1, end - start)
    base = [
        FFMPEG, "-y", "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{duration:.3f}",
        "-vf", _SCALE_PAD_VF, "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", str(out_path),
    ]
    if subprocess.run(base, capture_output=True).returncode == 0 and out_path.exists():
        return True
    # Secours: clip sans audio -> on ajoute une piste silencieuse
    silent = [
        FFMPEG, "-y", "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{duration:.3f}",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-map", "0:v:0", "-map", "1:a:0",
        "-vf", _SCALE_PAD_VF, "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest", str(out_path),
    ]
    return subprocess.run(silent, capture_output=True).returncode == 0 and out_path.exists()


def _concat_segments(segments: List[Path], out_path: Path) -> bool:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    list_file = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as lf:
            list_file = lf.name
            for seg in segments:
                safe = Path(seg).resolve().as_posix().replace("'", "'\\''")
                lf.write(f"file '{safe}'\n")
        cmd = [FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", list_file, "-c", "copy", str(out_path)]
        return subprocess.run(cmd, capture_output=True).returncode == 0 and out_path.exists()
    finally:
        if list_file and os.path.exists(list_file):
            os.remove(list_file)


# ════════════════════════════════════════════════════════════════════════════
# MONTAGE AUTOMATIQUE : découpe par DÉTECTION de la voiture (pas de trim manuel)
# ════════════════════════════════════════════════════════════════════════════
def make_intro_overlay_png(metadata: Dict[str, str], out_png: Path) -> bool:
    """Génère un calque semi-transparent (texte de présentation) à superposer sur
    le DÉBUT de la première vidéo, le temps que la voiture arrive."""
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (TARGET_W, TARGET_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Bandeau sombre semi-transparent pour la lisibilité.
    draw.rectangle([0, 0, TARGET_W, TARGET_H], fill=(10, 12, 16, 120))
    accent = (120, 180, 255, 255)
    white = (245, 245, 250, 255)

    def centered(text, y, font, color):
        if not text:
            return y
        w = draw.textlength(text, font=font)
        draw.text(((TARGET_W - w) / 2, y), text, font=font, fill=color)
        return y + font.size + 22

    f_title, f_sub, f_small = _load_font(92), _load_font(52), _load_font(38)
    cy = 300
    cy = centered(metadata.get("rallye", ""), cy, f_title, accent)
    cy = centered(metadata.get("date", ""), cy, f_small, white)
    cy += 24
    if metadata.get("pilote"):
        cy = centered(f"Pilote : {metadata['pilote']}", cy, f_sub, white)
    if metadata.get("copilote"):
        cy = centered(f"Copilote : {metadata['copilote']}", cy, f_sub, white)
    if metadata.get("monteur"):
        w = draw.textlength(f"Montage : {metadata['monteur']}", font=f_small)
        draw.text(((TARGET_W - w) / 2, TARGET_H - 110), f"Montage : {metadata['monteur']}",
                  font=f_small, fill=white)
    try:
        img.save(str(out_png))
        return True
    except Exception:
        return False


def detect_window(clip_path: str, model, frame_step: int = 3,
                  conf: float = 0.25, imgsz: int = 512):
    """Renvoie (arrivee_sec, disparition_sec) : 1re et dernière frame où la voiture
    (un numéro) est détectée dans le clip. (None, None) si jamais détectée."""
    try:
        import cv2
    except Exception:
        log.exception("cv2 indisponible - detection de fenetre impossible pour %s", clip_path)
        return None, None
    cap = cv2.VideoCapture(str(clip_path))
    if not cap.isOpened():
        return None, None
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    first = last = None
    idx = 0
    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            idx += 1
            if idx % max(1, frame_step) != 0:
                continue
            res = model(frame, verbose=False, imgsz=imgsz, conf=conf)
            if len(res[0].boxes) > 0:
                t = idx / fps
                if first is None:
                    first = t
                last = t
    finally:
        cap.release()
    return first, last


def _normalize_segment_overlay(src: str, start: float, end: float,
                               overlay_png: Path, overlay_until: float, out_path: Path) -> bool:
    """Comme _normalize_segment, mais superpose l'intro de t=0 à overlay_until."""
    duration = max(0.1, end - start)
    fc = (f"[0:v]{_SCALE_PAD_VF}[v];"
          f"[v][1:v]overlay=0:0:enable='lte(t,{overlay_until:.3f})'[vout]")
    base = [
        FFMPEG, "-y", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(src),
        "-loop", "1", "-i", str(overlay_png),
        "-filter_complex", fc, "-map", "[vout]", "-map", "0:a:0",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest", str(out_path),
    ]
    if subprocess.run(base, capture_output=True).returncode == 0 and out_path.exists():
        return True
    # Secours : clip sans audio -> piste silencieuse
    silent = [
        FFMPEG, "-y", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(src),
        "-loop", "1", "-i", str(overlay_png),
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-filter_complex", fc, "-map", "[vout]", "-map", "2:a:0",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest", str(out_path),
    ]
    return subprocess.run(silent, capture_output=True).returncode == 0 and out_path.exists()


def build_auto_montage(
    items: List[Dict],
    metadata: Dict[str, str],
    out_path: str,
    model_path: str,
    margin: float = 2.0,
    intro_max: float = 7.0,
    frame_step: int = 3,
    on_event: Optional[Callable[[dict], None]] = None,
    stop_event: Optional[Event] = None,
) -> bool:
    """Montage AUTOMATIQUE : on choisit seulement l'ORDRE (items = liste ordonnée
    de {"path": clip}). Chaque clip est découpé [arrivée - marge ; disparition + marge].
    Le 1er clip garde le début (intro de présentation superposée) jusqu'à l'arrivée,
    pour une durée max de intro_max secondes."""
    def emit(t, **kw):
        if on_event is not None:
            on_event({"type": t, **kw})

    if not ffmpeg_available():
        emit("montage_error", message="ffmpeg introuvable.")
        return False
    if not items:
        emit("montage_error", message="Aucune vidéo à monter.")
        return False
    try:
        from ultralytics import YOLO
        model = YOLO(str(model_path))
    except Exception as exc:
        emit("montage_error", message=f"Modèle YOLO illisible : {exc}")
        return False

    out = Path(out_path)
    work = Path(tempfile.mkdtemp(prefix="rallye_automontage_"))
    segments: List[Path] = []
    overlay_png = work / "intro_overlay.png"
    make_intro_overlay_png(metadata, overlay_png)
    total = len(items)
    emit("auto_start", total=total)
    try:
        for i, item in enumerate(items, start=1):
            if stop_event is not None and stop_event.is_set():
                emit("auto_stopped")
                return False
            clip = item["path"]
            dur = get_video_duration(clip)
            emit("auto_step", index=i, total=total, message=f"Analyse {i}/{total} : {Path(clip).name}")
            arrival, disappear = detect_window(clip, model, frame_step=frame_step)
            if arrival is None:
                arrival, disappear = 0.0, dur  # pas de détection -> clip entier
                emit("auto_step", index=i, total=total,
                     message=f"  (voiture non détectée dans {Path(clip).name}, clip gardé entier)")

            seg = work / f"seg_{i:03d}.mp4"
            if i == 1:
                lead = min(arrival, intro_max)         # intro max 7s
                start = max(0.0, arrival - lead)
                end = min(dur, disappear + margin)
                ok = _normalize_segment_overlay(clip, start, end, overlay_png,
                                                overlay_until=lead, out_path=seg)
            else:
                start = max(0.0, arrival - margin)
                end = min(dur, disappear + margin)
                ok = _normalize_segment(clip, start, end, seg)
            if ok:
                segments.append(seg)
            else:
                emit("auto_step", index=i, total=total,
                     message=f"  échec sur {Path(clip).name}")

        if not segments:
            emit("montage_error", message="Aucun segment exploitable.")
            return False
        emit("auto_step", message="Assemblage final…")
        ok = _concat_segments(segments, out)
        emit("auto_done", output=str(out), ok=ok)
        return ok
    finally:
        shutil.rmtree(work, ignore_errors=True)


def build_titled_montage(
    items: List[Dict],
    metadata: Dict[str, str],
    out_path: str,
    intro_seconds: float = 4.0,
    dark_intro: bool = True,
    on_event: Optional[Callable[[dict], None]] = None,
    stop_event: Optional[Event] = None,
) -> bool:
    """Construit un montage final: carte d'intro + clips découpés (dans l'ordre fourni).

    items: liste ordonnée de {"path": str, "start": float, "end": float}
    metadata: {"rallye","date","pilote","copilote","monteur","logo"}
    """
    def emit(event_type: str, **payload) -> None:
        if on_event is not None:
            on_event({"type": event_type, **payload})

    if not ffmpeg_available():
        emit("montage_error", message="ffmpeg introuvable: montage impossible.")
        return False
    if not items:
        emit("montage_error", message="Aucune vidéo à monter.")
        return False

    out = Path(out_path)
    work = Path(tempfile.mkdtemp(prefix="rallye_montage_"))
    segments: List[Path] = []
    try:
        total = len(items)
        emit("titled_start", total=total)

        # 1) Carte d'intro
        if intro_seconds and intro_seconds > 0:
            intro_png = work / "intro.png"
            intro_clip = work / "intro.mp4"
            if make_intro_image(metadata, intro_png, dark=dark_intro) and \
                    _make_intro_clip(intro_png, intro_clip, intro_seconds):
                segments.append(intro_clip)
                emit("titled_step", step="intro", message="Carte d'intro générée")
            else:
                emit("titled_step", step="intro", message="Intro ignorée (échec)")

        # 2) Découpe + normalisation de chaque clip
        for i, item in enumerate(items, start=1):
            if stop_event is not None and stop_event.is_set():
                emit("titled_stopped")
                return False
            seg = work / f"seg_{i:03d}.mp4"
            emit("titled_step", step="clip", index=i, total=total,
                 message=f"Clip {i}/{total}: {Path(item['path']).name}")
            if _normalize_segment(item["path"], float(item["start"]), float(item["end"]), seg):
                segments.append(seg)
            else:
                emit("titled_step", step="clip", message=f"Échec sur {Path(item['path']).name}")

        if not segments:
            emit("montage_error", message="Aucun segment exploitable.")
            return False

        # 3) Concaténation finale
        emit("titled_step", step="concat", message="Assemblage final…")
        ok = _concat_segments(segments, out)
        emit("titled_done", output=str(out), ok=ok)
        return ok
    finally:
        shutil.rmtree(work, ignore_errors=True)
