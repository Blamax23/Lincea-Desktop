"""Montage automatique de Lincea Desktop, pense pour les PC modestes.

Remplace (pour cette interface) classifier/src/montage.py, sans le modifier :
meme resultat (un clip par passage, coupe [arrivee - marge ; sortie + marge],
carte de presentation sur le debut du premier, 1920 x 1080 a 30 i/s), mais :

1. la fenetre du passage est REPRISE DU TRI quand c'est possible
   (_PROGRESS.json : debut et fin du passage dans la video copiee telle
   quelle dans le dossier du numero) -> ni decodage ni detection ;
2. sinon, detection allegee : ffmpeg decode la video en petit (640 px) et
   YOLO la parcourt a 4 images/s, puis affine a 16 images/s autour de
   l'arrivee et de la sortie (au lieu de 17 analyses/s sur toute la video,
   en pleine taille, pour des rushes en 50 i/s) ;
3. encodage materiel quand la machine le permet (VideoToolbox sur Mac ;
   NVENC, Quick Sync ou AMF sous Windows), teste avant usage, avec retour a
   x264 au moindre echec.

Deux modes de rendu :
- « rapide » (qualite d'origine) : la video est COPIEE, sans decodage ni
  reencodage ; seul le debut du premier clip (sous la carte de presentation)
  est encode, au format de la camera, et raccorde sur une image cle. Les
  coupes tombent sur des images cles (marge allongee de moins d'un GOP).
  Exige des clips au meme format H.264 ; sinon, ou au moindre echec, le
  montage repasse en « compact ». Fichier 3 a 5 fois plus lourd.
- « compact » : tout est reencode en 1920 x 1080 a 30 i/s (moteur d'origine).

Memes evenements que l'ancien moteur (auto_start, auto_step, auto_done,
auto_stopped, montage_error) : la page Monter n'a rien a changer.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

import perf
from fftools import FFMPEG, FFPROBE, ffmpeg_available
from log_setup import get_logger
from montage import MEASURES_DIR, TARGET_FPS, TARGET_H, TARGET_W, make_intro_overlay_png

log = get_logger("desktop")

PROGRESS_FILE = "_PROGRESS.json"   # = engine.PROGRESS_FILE (engine non importe : lourd)
SCAN_FPS = 4                       # balayage : images analysees par seconde de video
REFINE_FPS = 16                    # affinage autour de l'arrivee et de la sortie
EDGE_GAP = 2.0                     # s sans detection = la voiture est partie (= marge du montage)
SCAN_WIDTH = 640                   # largeur des images analysees
DETECT_IMGSZ = 512
DETECT_CONF = 0.25
WINDOW_TOLERANCE = 0.5             # s : fin de passage au-dela de la duree du clip -> refusee

_VF = (f"scale={TARGET_W}:{TARGET_H}:force_original_aspect_ratio=decrease,"
       f"pad={TARGET_W}:{TARGET_H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={TARGET_FPS}")
_AUDIO = ["-c:a", "aac", "-ar", "48000", "-ac", "2"]
# Pas de fenetre de console qui clignote a chaque ffmpeg sous Windows.
_NO_WINDOW = {"creationflags": 0x08000000} if sys.platform == "win32" else {}


def _run(cmd, timeout=None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, timeout=timeout, **_NO_WINDOW)


# ── Informations sur une video ───────────────────────────────────────────────
def probe(path) -> dict:
    """{"duration", "width", "height", "audio", "codec", "fps", "pix_fmt",
    "profile", "level"} via ffprobe ({} si illisible)."""
    try:
        res = _run([FFPROBE, "-v", "error", "-show_entries",
                    "stream=codec_type,codec_name,width,height,r_frame_rate,pix_fmt,profile,level"
                    ":format=duration", "-of", "json", str(path)], timeout=30)
        data = json.loads(res.stdout or b"{}")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        return {}
    try:
        duration = float((data.get("format") or {}).get("duration") or 0)
    except ValueError:
        duration = 0.0
    return {"duration": duration, "width": int(video.get("width") or 0),
            "height": int(video.get("height") or 0),
            "audio": any(s.get("codec_type") == "audio" for s in streams),
            "codec": video.get("codec_name") or "", "fps": video.get("r_frame_rate") or "",
            "pix_fmt": video.get("pix_fmt") or "", "profile": video.get("profile") or "",
            "level": video.get("level")}


# ── 1. Fenetre du passage reprise du tri ─────────────────────────────────────
_progress_cache = {}
_progress_lock = threading.Lock()


def _load_progress(path: Path) -> dict:
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return {}
    with _progress_lock:
        cached = _progress_cache.get(path)
        if cached and cached[0] == mtime:
            return cached[1]
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            data = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            data = {}
        _progress_cache[path] = (mtime, data)
        return data


def sort_window(clip, duration: float = None):
    """(debut, fin) du passage dans `clip` d'apres le tri, ou None.

    Seul cas exact : la video avait UN passage et a ete copiee (ou deplacee)
    telle quelle dans le dossier de son numero -> memes instants que dans
    l'original. Un clip DECOUPE (plusieurs passages) commence a une image
    cle inconnue avant la marge : il repasse par la detection. Le clip est
    retrouve par son nom, meme deplace dans Verifier ; un nom ambigu (deux
    cartes SD avec un C0001.MP4) ou renomme est detecte, pas devine."""
    clip = Path(clip)
    root = next((d for d in (clip.parent, clip.parent.parent, clip.parent.parent.parent)
                 if (d / PROGRESS_FILE).is_file()), None)
    if root is None:
        return None
    found = []
    for rel, rec in _load_progress(root / PROGRESS_FILE).items():
        passages = (rec.get("passages") or []) if isinstance(rec, dict) else []
        if len(passages) != 1:
            continue
        p = passages[0]
        saved = Path(str(p.get("clip") or ""))
        if saved.name != clip.name or saved.name != Path(rel).name:
            continue   # autre fichier, ou clip decoupe (nom different de la source)
        found.append(p)
    if len(found) > 1:   # homonymes : on garde celui du dossier (numero) ou il est maintenant
        here = clip.parent.name
        found = [p for p in found
                 if Path(str(p.get("clip"))).parent.name == here or str(p.get("number")) == here]
    if len(found) != 1:
        return None
    try:
        start, end = float(found[0]["start_sec"]), float(found[0]["end_sec"])
    except (KeyError, TypeError, ValueError):
        return None
    if not 0 <= start <= end:
        return None
    if duration and end > duration + WINDOW_TOLERANCE:
        return None   # le fichier n'est plus celui du tri
    return start, end


# ── 2. Detection allegee ─────────────────────────────────────────────────────
def scan_frames(path, info: dict, stop_event=None, fps: float = SCAN_FPS,
                start: float = 0.0, duration: float = None, width: int = SCAN_WIDTH):
    """Images (temps_s, image BGR) de [start ; start + duration], a `fps`
    images/s et `width` px de large, decodees par ffmpeg (multi-thread, avec
    une reduction de bonne qualite : « area » garde les petits numeros)."""
    import numpy as np
    w, h = info.get("width") or 0, info.get("height") or 0
    if not w or not h:
        return
    out_w = min(width, w) // 2 * 2
    out_h = max(2, round(h * out_w / w / 2) * 2)
    size = out_w * out_h * 3
    cmd = [FFMPEG, "-v", "error", "-nostdin"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if duration is not None:
        cmd += ["-t", f"{max(0.05, duration):.3f}"]
    cmd += ["-i", str(path), "-an", "-sn", "-dn",
            "-vf", f"fps={fps},scale={out_w}:{out_h}:flags=area",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            bufsize=size * 2, **_NO_WINDOW)
    n = 0
    try:
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            with perf.stage("decodage"):
                buf = proc.stdout.read(size)
            if len(buf) < size:
                return
            yield start + n / fps, np.frombuffer(buf, np.uint8).reshape(out_h, out_w, 3)
            n += 1
    finally:
        perf.count("images_decodees", n)
        proc.kill()
        proc.wait()
        proc.stdout.close()


def _seen(model, frame) -> bool:
    perf.count("images_apex")
    with perf.stage("apex"):
        res = model(frame, verbose=False, imgsz=DETECT_IMGSZ, conf=DETECT_CONF)
    return len(res[0].boxes) > 0


def detect_window(path, model, info: dict, stop_event=None):
    """(arrivee_s, sortie_s) : premiere et derniere image ou un numero est
    detecte ; (None, None) si jamais.

    1. balayage a SCAN_FPS sur toute la video ;
    2. affinage a REFINE_FPS dans les EDGE_GAP s avant la premiere detection,
       et apres la derniere jusqu'a EDGE_GAP s sans voiture : une voiture qui
       s'eloigne n'est plus vue que par intermittence, un balayage lache
       couperait sa sortie."""
    first = last = None
    for t, frame in scan_frames(path, info, stop_event):
        if _seen(model, frame):
            if first is None:
                first = t
            last = t
    if first is None or (stop_event is not None and stop_event.is_set()):
        return None, None

    lo = max(0.0, first - EDGE_GAP)
    for t, frame in scan_frames(path, info, stop_event, REFINE_FPS, lo, first - lo):
        if _seen(model, frame):
            first = min(first, t)
            break
    for t, frame in scan_frames(path, info, stop_event, REFINE_FPS, last):
        if _seen(model, frame):
            last = max(last, t)
        elif t - last > EDGE_GAP:
            break
    return first, last


# ── 3. Encodeur ──────────────────────────────────────────────────────────────
HW_CANDIDATES = {
    "darwin": ["h264_videotoolbox"],
    "win32": ["h264_nvenc", "h264_qsv", "h264_amf"],   # NVIDIA, Intel Quick Sync, AMD
    "linux": ["h264_nvenc"],
}
ENCODER_LABELS = {
    "h264_videotoolbox": "matériel (Apple VideoToolbox)",
    "h264_nvenc": "matériel (NVIDIA NVENC)",
    "h264_qsv": "matériel (Intel Quick Sync)",
    "h264_amf": "matériel (AMD AMF)",
    "libx264": "logiciel (x264)",
}
_HW_RATE = ["-b:v", "12M", "-maxrate", "16M", "-bufsize", "24M"]
_encoder = None
_encoder_lock = threading.Lock()


def encoder_args(enc: str) -> list:
    if enc == "h264_videotoolbox":
        return ["-c:v", enc, *_HW_RATE, "-pix_fmt", "yuv420p"]
    if enc == "h264_nvenc":
        return ["-c:v", enc, "-preset", "p4", *_HW_RATE, "-pix_fmt", "yuv420p"]
    if enc == "h264_qsv":
        return ["-c:v", enc, "-preset", "veryfast", *_HW_RATE, "-pix_fmt", "nv12"]
    if enc == "h264_amf":
        return ["-c:v", enc, "-quality", "speed", *_HW_RATE, "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"]


def _encoder_works(enc: str) -> bool:
    """Un encodeur liste par ffmpeg peut manquer de pilote ou de carte : on
    encode une seconde de mire pour le savoir."""
    cmd = [FFMPEG, "-v", "error", "-nostdin", "-f", "lavfi",
           "-i", f"testsrc2=s={TARGET_W}x{TARGET_H}:r={TARGET_FPS}", "-t", "1",
           *encoder_args(enc), "-f", "null", "-"]
    try:
        return _run(cmd, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def pick_encoder(refresh: bool = False) -> str:
    """Encodeur materiel qui fonctionne sur cette machine, sinon libx264.
    LINCEA_ENCODER=libx264 force l'encodage logiciel. Teste une fois par lancement."""
    global _encoder
    forced = os.environ.get("LINCEA_ENCODER", "").strip()
    if forced:
        return forced
    with _encoder_lock:
        if _encoder and not refresh:
            return _encoder
        try:
            listed = _run([FFMPEG, "-hide_banner", "-encoders"], timeout=30).stdout.decode("utf-8", "replace")
        except (OSError, subprocess.TimeoutExpired):
            listed = ""
        platform_key = "win32" if sys.platform == "win32" else sys.platform
        _encoder = next((e for e in HW_CANDIDATES.get(platform_key, [])
                         if f" {e} " in listed and _encoder_works(e)), "libx264")
        log.info("Encodeur du montage : %s", _encoder)
        return _encoder


def encode_segment(src, start: float, end: float, info: dict, enc: str, out: Path,
                   overlay: Path = None, overlay_until: float = 0.0) -> bool:
    """Decoupe [start ; end], uniformise en 1920x1080 30 i/s, avec le son
    d'origine (ou un silence si la video n'en a pas) et, pour le premier
    clip, la carte de presentation jusqu'a `overlay_until`."""
    dur = max(0.1, end - start)
    cmd = [FFMPEG, "-y", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
           "-i", str(src)]
    inputs = 1
    if overlay is not None:
        cmd += ["-loop", "1", "-i", str(overlay)]
        inputs += 1
    if not info.get("audio"):
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    audio = "0:a:0" if info.get("audio") else f"{inputs}:a:0"
    if overlay is not None:
        cmd += ["-filter_complex",
                f"[0:v]{_VF}[v];[v][1:v]overlay=0:0:enable='lte(t,{overlay_until:.3f})'[vout]",
                "-map", "[vout]"]
    else:
        cmd += ["-filter_complex", f"[0:v]{_VF}[vout]", "-map", "[vout]"]
    cmd += ["-map", audio, *encoder_args(enc), *_AUDIO, "-t", f"{dur:.3f}", str(out)]
    res = _run(cmd)
    if res.returncode != 0:
        log.warning("Encodage %s impossible (%s) : %s", Path(src).name, enc,
                    res.stderr.decode("utf-8", "replace")[-500:])
    return res.returncode == 0 and out.exists() and out.stat().st_size > 0


def concat(segments, out: Path) -> bool:
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as lf:
        for seg in segments:
            lf.write("file '" + Path(seg).resolve().as_posix().replace("'", "'\\''") + "'\n")
        list_file = lf.name
    try:
        res = _run([FFMPEG, "-y", "-v", "error", "-nostdin", "-f", "concat", "-safe", "0",
                    "-i", list_file, "-c", "copy", "-movflags", "+faststart", str(out)])
        return res.returncode == 0 and out.exists()
    finally:
        os.remove(list_file)


# ── Mode rapide : copie sans reencodage ──────────────────────────────────────
MODES = ("rapide", "compact")
MODE_LABELS = {"rapide": "Rapide, qualité d'origine", "compact": "Compact, 1080p 30 i/s"}
_X264_PROFILES = {"High": "high", "Main": "main", "Constrained Baseline": "baseline",
                  "Baseline": "baseline"}


def keyframes(path) -> list:
    """Instants des images cles de la video (lecture du conteneur, sans decodage)."""
    try:
        res = _run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                    "packet=pts_time,flags", "-of", "csv=p=0", str(path)], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for line in res.stdout.decode("utf-8", "replace").splitlines():
        pts, _, flags = line.partition(",")
        if "K" in flags:
            try:
                out.append(float(pts))
            except ValueError:
                continue
    return sorted(out)


def fast_compatible(infos) -> str:
    """"" si les clips peuvent etre copies et raccordes tels quels, sinon la
    raison (affichable) du passage en mode compact."""
    if not infos:
        return "aucun clip"
    ref = infos[0]
    if ref.get("codec") != "h264":
        return f"vidéo {ref.get('codec') or 'inconnue'} (H.264 requis)"
    if ref.get("pix_fmt") != "yuv420p" or ref.get("profile") not in _X264_PROFILES:
        return f"format caméra non géré ({ref.get('profile')}, {ref.get('pix_fmt')})"
    keys = ("codec", "width", "height", "fps", "pix_fmt", "profile", "level")
    for info in infos[1:]:
        diff = [k for k in keys if info.get(k) != ref.get(k)]
        if diff:
            return "clips de formats différents (" + ", ".join(diff) + ")"
    return ""


def _audio_inputs(info: dict, first_extra: int):
    """(arguments d'entree, flux audio a garder) : son d'origine, ou silence."""
    if info.get("audio"):
        return [], "0:a:0"
    return ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"], f"{first_extra}:a:0"


def copy_segment(src, start: float, end: float, info: dict, out: Path) -> bool:
    """Copie [start ; end] SANS reencoder la video : `start` doit etre une
    image cle (la coupe y tombe exactement, son compris). Sortie MPEG-TS avec
    les parametres de la camera dans le flux, pour un raccord propre."""
    extra, audio = _audio_inputs(info, 1)
    dur = max(0.1, end - start)
    cmd = [FFMPEG, "-y", "-v", "error", "-nostdin", "-ss", f"{start + 0.0005:.4f}", "-i", str(src),
           *extra, "-map", "0:v:0", "-map", audio, "-c:v", "copy", *_AUDIO,
           "-bsf:v", "h264_mp4toannexb", "-t", f"{dur:.3f}", "-f", "mpegts", str(out)]
    res = _run(cmd)
    if res.returncode != 0:
        log.warning("Copie de %s impossible : %s", Path(src).name, res.stderr.decode("utf-8", "replace")[-500:])
    return res.returncode == 0 and out.exists() and out.stat().st_size > 0


def intro_segment(src, start: float, end: float, info: dict, overlay: Path,
                  overlay_until: float, out: Path) -> bool:
    """Debut du premier clip, sous la carte de presentation : encode (x264) au
    format exact de la camera (taille, cadence, profil, niveau) pour se
    raccorder a la suite copiee."""
    extra, audio = _audio_inputs(info, 2)
    dur = max(0.1, end - start)
    w, h = info["width"], info["height"]
    level = info.get("level")
    cmd = [FFMPEG, "-y", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
           "-i", str(src), "-framerate", info.get("fps") or "30", "-loop", "1", "-i", str(overlay),
           *extra, "-filter_complex",
           f"[1:v]scale={w}:{h}[o];[0:v][o]overlay=0:0:enable='lte(t,{overlay_until:.3f})':shortest=1[vout]",
           "-map", "[vout]", "-map", audio, "-c:v", "libx264", "-preset", "veryfast",
           "-profile:v", _X264_PROFILES[info["profile"]], "-pix_fmt", "yuv420p"]
    if isinstance(level, int) and level > 0:
        cmd += ["-level", f"{level / 10:.1f}"]
    cmd += [*_AUDIO, "-bsf:v", "h264_mp4toannexb", "-t", f"{dur:.3f}", "-f", "mpegts", str(out)]
    res = _run(cmd)
    if res.returncode != 0:
        log.warning("Carte de presentation impossible : %s", res.stderr.decode("utf-8", "replace")[-500:])
    return res.returncode == 0 and out.exists() and out.stat().st_size > 0


def concat_ts(segments, out: Path) -> bool:
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as lf:
        for seg in segments:
            lf.write("file '" + Path(seg).resolve().as_posix().replace("'", "'\\''") + "'\n")
        list_file = lf.name
    try:
        res = _run([FFMPEG, "-y", "-v", "error", "-nostdin", "-f", "concat", "-safe", "0",
                    "-i", list_file, "-c", "copy", "-bsf:a", "aac_adtstoasc",
                    "-movflags", "+faststart", str(out)])
        return res.returncode == 0 and out.exists()
    finally:
        os.remove(list_file)


def decodes_cleanly(path, start: float = 0.0, duration: float = None) -> bool:
    """Le passage [start ; start + duration] du film se decode sans erreur."""
    cmd = [FFMPEG, "-v", "error", "-nostdin", "-ss", f"{max(0.0, start):.3f}"]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    try:
        res = _run(cmd + ["-i", str(path), "-f", "null", "-"], timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return res.returncode == 0 and not res.stderr.strip()


def _fast_plan(start, end, lead, keys):
    """Mode rapide : (debut copie, fin, coupure carte/copie ou None). La copie
    demarre a l'image cle qui precede `start` ; pour le 1er clip, la carte est
    encodee jusqu'a la 1re image cle apres sa fin, puis la suite est copiee."""
    k0 = max([k for k in keys if k <= start + 1e-3] or [0.0])
    if lead <= 0:
        return k0, end, None
    cut = next((k for k in keys if k >= start + lead - 1e-3 and k > start), None)
    return start, end, (cut if cut is not None and cut < end - 0.1 else end)


# ── Montage ──────────────────────────────────────────────────────────────────
class _HardwareFailed(Exception):
    pass


class _FastFailed(Exception):
    pass


def build_auto_montage(items, metadata, out_path, model_path, margin=2.0, intro_max=7.0,
                       on_event=None, stop_event=None, mode="rapide") -> bool:
    """Monte les clips dans l'ordre de `items` ([{"path": ...}]) vers `out_path`."""
    rec = perf.Recorder()
    started = datetime.now()
    stats = {"fenetres_tri": 0, "detections": 0, "mode_demande": mode}
    with perf.recording(rec):
        ok, enc = _build(items, metadata, Path(out_path), model_path, margin, intro_max,
                         on_event, stop_event, stats, mode if mode in MODES else "rapide")
    _save_measures(rec, started, items, out_path, ok, on_event,
                   {"margin": margin, "intro_max": intro_max, "modele": Path(model_path).name,
                    "encodeur": enc, "analyse_ips": SCAN_FPS, **stats})
    return ok


def _build(items, metadata, out, model_path, margin, intro_max, on_event, stop_event, stats, mode):
    def emit(t, **kw):
        if on_event is not None:
            on_event({"type": t, **kw})

    def stopped():
        return stop_event is not None and stop_event.is_set()

    if not ffmpeg_available():
        emit("montage_error", message="ffmpeg introuvable.")
        return False, None
    if not items:
        emit("montage_error", message="Aucune vidéo à monter.")
        return False, None

    total = len(items)
    emit("auto_start", total=total)
    with perf.stage("decodage"):
        infos = [probe(item["path"]) for item in items]
    enc = None
    if mode == "rapide":
        why = fast_compatible([i for i in infos if i])
        if why:
            mode = "compact"
            emit("auto_step", message=f"Mode rapide impossible : {why}. Mode compact utilisé.")
    if mode == "compact":
        with perf.stage("choix_encodeur"):
            enc = pick_encoder()
    emit("auto_step", message=f"Mode {MODE_LABELS[mode]}" +
         (f", encodage {ENCODER_LABELS.get(enc, enc)}." if enc else " : vidéo copiée sans réencodage."))

    work = Path(tempfile.mkdtemp(prefix="lincea_montage_"))
    model = None
    windows = {}   # i -> (start, end, lead, how) : calcule une fois, meme si on recommence
    try:
        overlay = work / "intro.png"
        with perf.stage("titre"):
            make_intro_overlay_png(metadata, overlay)

        while True:
            segments = []
            junction = None    # instant du raccord carte -> copie dans le film (mode rapide)
            elapsed_film = 0.0
            try:
                for i, item in enumerate(items, start=1):
                    if stopped():
                        emit("auto_stopped")
                        return False, enc
                    clip, info = item["path"], infos[i - 1]
                    name = Path(clip).name
                    if not info:
                        emit("auto_step", index=i, total=total, message=f"  {name} illisible, ignoré.")
                        continue
                    if i not in windows:
                        win = sort_window(clip, info["duration"])
                        if win is not None:
                            stats["fenetres_tri"] += 1
                            how = "passage repris du tri"
                        else:
                            if model is None:
                                with perf.stage("chargement_yolo"):
                                    from ultralytics import YOLO
                                    model = YOLO(str(model_path))
                            emit("auto_step", index=i, total=total, message=f"Analyse {i}/{total} : {name}")
                            win = detect_window(clip, model, info, stop_event)
                            if stopped():
                                emit("auto_stopped")
                                return False, enc
                            stats["detections"] += 1
                            how = "passage détecté"
                            if win[0] is None:
                                win = (0.0, info["duration"])
                                emit("auto_step", index=i, total=total,
                                     message=f"  (voiture non détectée dans {name}, clip gardé entier)")
                        arrival, leave = win
                        dur = info["duration"] or leave
                        if i == 1:
                            lead = min(arrival, intro_max)
                            windows[i] = (max(0.0, arrival - lead), min(dur, leave + margin), lead, how)
                        else:
                            windows[i] = (max(0.0, arrival - margin), min(dur, leave + margin), 0.0, how)
                    start, end, lead, how = windows[i]
                    emit("auto_step", index=i, total=total, message=f"Clip {i}/{total} : {name} ({how})")

                    if mode == "rapide":
                        with perf.stage("cles"):
                            keys = keyframes(clip)
                        if not keys:
                            raise _FastFailed(f"images clés illisibles dans {name}")
                        cstart, cend, cut = _fast_plan(start, end, lead if i == 1 else 0.0, keys)
                        if cut is not None:
                            seg = work / f"seg_{i:03d}a.ts"
                            with perf.stage("carte"):
                                if not intro_segment(clip, cstart, cut, info, overlay, lead, seg):
                                    raise _FastFailed("carte de présentation")
                            segments.append(seg)
                            junction = elapsed_film + (cut - cstart)
                            cstart = cut
                        if cend - cstart > 0.1:
                            seg = work / f"seg_{i:03d}b.ts"
                            with perf.stage("copie"):
                                if not copy_segment(clip, cstart, cend, info, seg):
                                    raise _FastFailed(f"copie de {name}")
                            segments.append(seg)
                        perf.count("secondes_copiees", round(max(0.0, cend - cstart), 2))
                        elapsed_film += cend - (start if cut is not None else cstart)
                        continue

                    seg = work / f"seg_{i:03d}.mp4"
                    with perf.stage("ffmpeg_segments"):
                        ok = encode_segment(clip, start, end, info, enc, seg,
                                            overlay if i == 1 else None, lead)
                    if not ok and enc != "libx264":
                        raise _HardwareFailed
                    perf.count("secondes_montees", round(max(0.0, end - start), 2))
                    if ok:
                        segments.append(seg)
                    else:
                        emit("auto_step", index=i, total=total, message=f"  échec sur {name}")

                if not segments:
                    emit("montage_error", message="Aucun segment exploitable.")
                    return False, enc
                emit("auto_step", message="Assemblage final…")
                with perf.stage("ffmpeg_assemblage"):
                    if mode == "rapide":
                        ok = concat_ts(segments, out)
                        # Raccord carte (x264) -> camera : verifie au decodage, sinon compact.
                        if not ok or (junction is not None and not decodes_cleanly(out, junction - 1.0, 2.0)):
                            raise _FastFailed("raccord illisible")
                    else:
                        ok = concat(segments, out)
                break
            except _HardwareFailed:
                # Pilote absent ou capricieux : tout est refait en x264, pour que les
                # segments soient identiques (sinon l'assemblage sans re-encodage casse).
                log.warning("Encodeur %s en echec pendant le montage : retour a libx264", enc)
                emit("auto_step", message="Encodage matériel indisponible : passage en encodage logiciel.")
                enc = "libx264"
            except _FastFailed as exc:
                log.warning("Mode rapide impossible (%s) : retour au mode compact", exc)
                emit("auto_step", message=f"Mode rapide impossible ({exc}) : passage en mode compact.")
                mode = "compact"
                with perf.stage("choix_encodeur"):
                    enc = pick_encoder()
            for f in list(work.glob("seg_*")):
                f.unlink(missing_ok=True)
            out.unlink(missing_ok=True)

        stats["mode"] = mode
        emit("auto_done", output=str(out), ok=ok)
        return ok, enc
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _save_measures(rec, started, items, out_path, ok, on_event, params):
    """Meme format et meme dossier que l'ancien moteur (mesures_montage/)."""
    elapsed = (datetime.now() - started).total_seconds()
    data = {"debut": started.isoformat(timespec="seconds"), "duree_s": round(elapsed, 3),
            "sortie": str(out_path), "reussi": bool(ok), "clips": len(items),
            "moteur": "lincea_desktop", "parametres": params,
            "environnement": perf.environment_info(), **rec.to_dict()}
    path = MEASURES_DIR / f"{started:%Y%m%d_%H%M%S}_{Path(out_path).stem}.json"
    try:
        MEASURES_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        log.exception("Mesures du montage non enregistrees (%s)", path)
        return
    if on_event is not None and rec.stages:
        on_event({"type": "auto_step", "message": (
            f"Temps par étape : {perf.breakdown_line(rec.stages)} — total {elapsed:.0f} s "
            f"({params['fenetres_tri']} passage(s) repris du tri, {params['detections']} détecté(s))")})
