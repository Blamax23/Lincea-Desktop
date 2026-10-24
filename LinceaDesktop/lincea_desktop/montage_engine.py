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
  reencodage ; seuls le debut et la fin de chaque clip (fondus, carte de
  presentation) sont encodes, au format exact de la camera, et raccordes a
  la partie copiee sur des images cles. Exige des clips au meme format
  H.264 ; sinon, ou au moindre echec, le montage repasse en « compact ».
  Fichier 3 a 5 fois plus lourd.
- « compact » : tout est reencode en 1920 x 1080 a 30 i/s.

Rendu commun aux deux modes :
- fondus partout : ouverture et fin du film depuis/vers le noir, fondu au
  noir court entre deux passages ;
- son : une seule piste pour tout le film, calee image par image sur la
  video ; chaque clip est amene au meme volume (-16 LUFS, gain fixe : la
  voiture qui approche reste plus forte), limiteur, fondus ;
- assemblage sur des durees exactes (nombre d'images / cadence) : plus
  d'accroc de quelques centiemes de seconde a chaque raccord ;
- carte de presentation (card.py) qui apparait et disparait en fondu ;
- coupes : marges avant et apres distinctes, ou coupes reglees a la main
  pour chaque clip (items[i]["start"], ["end"]).

Memes evenements que l'ancien moteur (auto_start, auto_step, auto_done,
auto_stopped, montage_error) : la page Monter n'a rien a changer.
"""
import json
import os
import re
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
from montage import MEASURES_DIR, TARGET_FPS, TARGET_H, TARGET_W

from . import card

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
# Fondus (s) et carte de presentation.
FADE_FILM_IN = 0.8                 # ouverture du film depuis le noir
FADE_FILM_OUT = 1.2                # fin du film vers le noir
FADE_JOIN = 0.35                   # fondu au noir de chaque cote d'un raccord
AUDIO_JOIN = 0.2                   # fondu du son de chaque cote d'un raccord
CARD_DELAY, CARD_IN, CARD_OUT = 0.3, 0.5, 0.7
TARGET_LUFS = -16.0               # volume vise pour chaque clip
MAX_BOOST_DB = 20.0                # amplification maximale (clip presque muet : pas de souffle)
LIMITER = "alimiter=limit=0.89:level=false"   # ~ -1 dB : pas de saturation apres le gain
MIN_CLIP = 0.5                     # s : duree minimale d'un clip coupe a la main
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


# ── Rendu des morceaux ───────────────────────────────────────────────────────
MODES = ("rapide", "compact")
MODE_LABELS = {"rapide": "Rapide, qualité d'origine", "compact": "Compact, 1080p 30 i/s"}
_X264_PROFILES = {"High": "high", "Main": "main", "Constrained Baseline": "baseline",
                  "Baseline": "baseline"}


def scan_packets(path):
    """(images cles [(instant d'affichage, instant de decodage)], images dans
    le desordre ?) - lecture du conteneur, sans decodage.

    Affichage et decodage different souvent d'une image (Sony : image cle
    affichee a 0,48 s, decodee a 0,46 s) sans que l'ordre change. S'il
    change (vraies images B), une copie a l'image pres n'est pas garantie."""
    try:
        res = _run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                    "packet=pts_time,dts_time,flags", "-of", "csv=p=0", str(path)], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return [], False
    keys, last, reordered = [], None, False
    for line in res.stdout.decode("utf-8", "replace").splitlines():
        fields = line.split(",")
        if len(fields) < 3:
            continue
        try:
            pts = float(fields[0])
            dts = float(fields[1]) if fields[1] not in ("", "N/A") else pts
        except ValueError:
            continue
        if last is not None and pts <= last:
            reordered = True
        last = pts
        if "K" in fields[2]:
            keys.append((pts, dts))
    return sorted(keys), reordered


def keyframe_points(path) -> list:
    return scan_packets(path)[0]


def keyframes(path) -> list:
    """Instants (affichage) des images cles."""
    return [pts for pts, _dts in keyframe_points(path)]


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


def fps_value(fps: str) -> float:
    try:
        num, _, den = str(fps).partition("/")
        return float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def frame_count(path) -> int:
    """Nombre d'images d'un morceau (lecture du conteneur, sans decodage)."""
    try:
        res = _run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-count_packets",
                    "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(path)], timeout=60)
        # MPEG-TS : la valeur est repetee (programme puis flux) -> la premiere.
        values = [v.strip(" ,") for v in res.stdout.decode().split() if v.strip(" ,").isdigit()]
        return int(values[0]) if values else 0
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0


def _fades(dur: float, fade_in: float, fade_out: float) -> list:
    f = []
    if fade_in > 0:
        f.append(f"fade=t=in:st=0:d={min(fade_in, dur / 2):.3f}")
    if fade_out > 0:
        d = min(fade_out, dur / 2)
        f.append(f"fade=t=out:st={max(0.0, dur - d):.3f}:d={d:.3f}")
    return f


def card_filter(lead: float, w: int, h: int) -> str:
    """La carte apparait apres CARD_DELAY et disparait en fondu juste avant
    l'arrivee de la voiture (fondus raccourcis si l'arrivee est proche)."""
    d_in, d_out = min(CARD_IN, lead / 3), min(CARD_OUT, lead / 3)
    st_in = min(CARD_DELAY, lead / 4)
    return (f"scale={w}:{h},format=rgba,fade=t=in:st={st_in:.3f}:d={max(0.04, d_in):.3f}:alpha=1,"
            f"fade=t=out:st={max(0.0, lead - d_out):.3f}:d={max(0.04, d_out):.3f}:alpha=1")


def encode_part(src, a: float, b: float, info: dict, out: Path, *, compact: bool, enc: str,
                fade_in: float = 0.0, fade_out: float = 0.0, card_png: Path = None,
                lead: float = 0.0) -> bool:
    """Encode [a ; b] (video seule) : au format compact (1080p 30 i/s, `enc`)
    ou au format exact de la camera (x264, meme profil et niveau) pour se
    raccorder a une partie copiee. Fondus et carte en option."""
    dur = max(0.05, b - a)
    w, h = (TARGET_W, TARGET_H) if compact else (info["width"], info["height"])
    fps = str(TARGET_FPS) if compact else (info.get("fps") or "30")
    vf = ([_VF] if compact else []) + _fades(dur, fade_in, fade_out)
    cmd = [FFMPEG, "-y", "-v", "error", "-nostdin", "-ss", f"{a:.3f}", "-t", f"{dur:.3f}", "-i", str(src)]
    if card_png is not None and lead > 0:
        cmd += ["-framerate", fps, "-loop", "1", "-i", str(card_png)]
        graph = (f"[0:v]{','.join(vf) or 'null'}[v];[1:v]{card_filter(lead, w, h)}[c];"
                 f"[v][c]overlay=0:0:shortest=1[vout]")
    else:
        graph = f"[0:v]{','.join(vf) or 'null'}[vout]"
    cmd += ["-filter_complex", graph, "-map", "[vout]", "-an"]
    if compact:
        cmd += encoder_args(enc)
    else:
        # Sans images B (dts = pts, comme les parties copiees) et parametres
        # repetes a chaque image cle : apres une partie copiee, le decodeur
        # reprend bien ceux de x264 et non ceux de la camera.
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-profile:v", _X264_PROFILES[info["profile"]],
                "-pix_fmt", "yuv420p", "-bf", "0", "-x264-params", "repeat-headers=1"]
        level = info.get("level")
        if isinstance(level, int) and level > 0:
            cmd += ["-level", f"{level / 10:.1f}"]
    cmd += ["-t", f"{dur:.3f}", "-f", "mpegts", str(out)]
    res = _run(cmd)
    if res.returncode != 0:
        log.warning("Encodage de %s impossible (%s) : %s", Path(src).name, enc or "camera",
                    res.stderr.decode("utf-8", "replace")[-500:])
    return res.returncode == 0 and out.exists() and out.stat().st_size > 0


def copy_part(src, key_pts: float, key_dts: float, frames: int, out: Path) -> bool:
    """Copie `frames` images SANS reencoder, a partir de l'image cle affichee
    a key_pts. Video seule, parametres de la camera dans le flux (MPEG-TS)
    pour un raccord propre avec les parties encodees.

    Coupe a l'image pres, verifiee image par image sur des rushes Sony : un
    saut a l'entree (-ss avant -i) peut reculer d'une image cle, et une coupe
    en sortie se fait sur l'instant de DECODAGE. On saute donc 2 s avant,
    puis on coupe en sortie sur l'instant de decodage de l'image cle, et on
    compte les images (pas de duree : rien de trop a la fin)."""
    jump = max(0.0, key_pts - 2.0)
    cmd = [FFMPEG, "-y", "-v", "error", "-nostdin", "-ss", f"{jump:.4f}", "-i", str(src),
           "-ss", f"{max(0.0, key_dts - jump):.4f}", "-frames:v", str(frames),
           # dts = pts : sans images dans le desordre (verifie par scan_packets), c'est
           # exact, et les instants de decodage restent croissants aux raccords
           # avec les parties encodees (sinon doublons a la jonction).
           "-map", "0:v:0", "-c:v", "copy", "-an", "-bsf:v", "h264_mp4toannexb,setts=dts=PTS",
           "-f", "mpegts", str(out)]
    res = _run(cmd)
    if res.returncode != 0:
        log.warning("Copie de %s impossible : %s", Path(src).name, res.stderr.decode("utf-8", "replace")[-500:])
    return res.returncode == 0 and out.exists() and out.stat().st_size > 0


def fast_plan(start: float, end: float, keys: list, head_min: float, tail_min: float) -> list:
    """Mode rapide : [(« enc » | « copy », debut, fin)]. Debut et fin du clip
    (au moins head_min / tail_min : fondus, carte) sont encodes jusqu'a
    l'image cle la plus proche ; le milieu, entre deux images cles, est copie."""
    h = next((k for k in keys if k >= start + head_min - 1e-3 and k > start + 1e-3), None)
    t = max((k for k in keys if h is not None and h + 1e-3 < k <= end - tail_min + 1e-3), default=None)
    if h is None or t is None or t - h < 0.2:
        return [("enc", start, end)]
    return [("enc", start, h), ("copy", h, t), ("enc", t, end)]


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


def _list_file(entries) -> str:
    """Liste du demuxeur concat ; `duration` exacte de chaque morceau : le
    suivant commence pile a la fin du precedent (pas d'accroc)."""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as lf:
        for path, dur in entries:
            lf.write("file '" + Path(path).resolve().as_posix().replace("'", "'\\''") + "'\n")
            lf.write(f"duration {dur:.6f}\n")
        return lf.name


def concat_video(parts, out: Path) -> bool:
    """parts : [(chemin, duree_s)] -> une video seule, sans reencodage."""
    list_file = _list_file(parts)
    try:
        res = _run([FFMPEG, "-y", "-v", "error", "-nostdin", "-f", "concat", "-safe", "0",
                    "-i", list_file, "-c", "copy", "-an", str(out)])
        if res.returncode != 0:
            log.warning("Assemblage video impossible : %s", res.stderr.decode("utf-8", "replace")[-500:])
        return res.returncode == 0 and out.exists()
    finally:
        os.remove(list_file)


def clip_loudness(src, start: float, dur: float):
    """Volume integre (LUFS) de [start ; start + dur] du son de `src`, ou None
    (silence, son illisible). Ne decode que le son : rapide."""
    try:
        res = _run([FFMPEG, "-nostdin", "-nostats", "-ss", f"{start:.4f}", "-t", f"{dur:.4f}", "-i", str(src),
                    "-map", "0:a:0", "-af", "ebur128=framelog=quiet", "-f", "null", "-"], timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    values = re.findall(r"I:\s+(-?[\d.]+) LUFS", res.stderr.decode("utf-8", "replace"))
    if not values:
        return None
    lufs = float(values[-1])
    return lufs if lufs > -70 else None


def clip_gain(lufs) -> float:
    """Gain (dB) qui amene le clip a TARGET_LUFS, amplification plafonnee."""
    return 0.0 if lufs is None else min(MAX_BOOST_DB, TARGET_LUFS - lufs)


def build_audio(clips, out: Path) -> bool:
    """clips : [(source, debut_s, duree_s, a_du_son)] -> une piste continue :
    chaque morceau a la duree EXACTE de sa video et le meme volume (gain fixe
    par clip), fondus aux raccords ; puis limiteur et fondus du film."""
    cmd = [FFMPEG, "-y", "-v", "error", "-nostdin"]
    chains = []
    for i, (src, start, dur, has_audio) in enumerate(clips):
        gain = 0.0
        if has_audio:
            gain = clip_gain(clip_loudness(src, start, dur))
            cmd += ["-ss", f"{start:.4f}", "-t", f"{dur + 0.5:.4f}", "-i", str(src)]
        else:
            cmd += ["-f", "lavfi", "-t", f"{dur + 0.5:.4f}", "-i", "anullsrc=r=48000:cl=stereo"]
        perf.note(f"gain_clip_{i + 1}_db", round(gain, 1))
        fa = min(AUDIO_JOIN, dur / 4)
        chains.append(f"[{i}:a:0]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                      f"volume={gain:.2f}dB,apad,atrim=duration={dur:.6f},asetpts=PTS-STARTPTS,"
                      f"afade=t=in:d={fa:.3f},afade=t=out:st={max(0.0, dur - fa):.3f}:d={fa:.3f}[a{i}]")
    total = sum(c[2] for c in clips)
    fin, fout = min(FADE_FILM_IN, total / 3), min(FADE_FILM_OUT, total / 3)
    graph = ";".join(chains) + ";" + "".join(f"[a{i}]" for i in range(len(clips))) + (
        f"concat=n={len(clips)}:v=0:a=1[m];[m]{LIMITER},aresample=48000,"
        f"afade=t=in:d={fin:.3f},afade=t=out:st={max(0.0, total - fout):.3f}:d={fout:.3f},"
        f"atrim=duration={total:.6f}[aout]")
    cmd += ["-filter_complex", graph, "-map", "[aout]", "-c:a", "aac", "-b:a", "192k", str(out)]
    res = _run(cmd)
    if res.returncode != 0:
        log.warning("Son du montage impossible : %s", res.stderr.decode("utf-8", "replace")[-800:])
    return res.returncode == 0 and out.exists()


def mux(video: Path, audio: Path, out: Path) -> bool:
    out.parent.mkdir(parents=True, exist_ok=True)
    res = _run([FFMPEG, "-y", "-v", "error", "-nostdin", "-i", str(video), "-i", str(audio),
                "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-movflags", "+faststart", str(out)])
    return res.returncode == 0 and out.exists()


# ── Fenetres des clips ───────────────────────────────────────────────────────
def passage(clip, info: dict, load_model, stop_event=None):
    """(arrivee, sortie, provenance) du passage de la voiture dans le clip."""
    win = sort_window(clip, info.get("duration"))
    if win is not None:
        return win[0], win[1], "tri"
    model = load_model()
    arrival, leave = detect_window(clip, model, info, stop_event)
    if arrival is None:
        return None, None, "non détecté"
    return arrival, leave, "détecté"


def auto_cut(index: int, arrival, leave, duration: float, margin_before: float,
             margin_after: float, intro_max: float):
    """(debut, fin, duree de la carte) automatiques. Le 1er clip garde son
    debut, sous la carte, jusqu'a l'arrivee (intro_max s au plus)."""
    if arrival is None:
        lead = min(intro_max, duration / 3) if index == 1 else 0.0
        return 0.0, duration, lead
    end = min(duration, leave + margin_after) if duration else leave + margin_after
    if index == 1:
        lead = min(arrival, intro_max)
        return max(0.0, arrival - lead), end, lead
    return max(0.0, arrival - margin_before), end, 0.0


def plan_windows(paths, model_path, margin_before=2.0, margin_after=2.0, intro_max=7.0,
                 stop_event=None) -> list:
    """Pour la page Monter (coupes a la main) : duree, passage et coupe
    automatique de chaque clip."""
    model = {}

    def load_model():
        if "m" not in model:
            from ultralytics import YOLO
            model["m"] = YOLO(str(model_path))
        return model["m"]

    out = []
    for i, path in enumerate(paths, start=1):
        info = probe(path)
        if not info:
            out.append({"path": str(path), "error": "illisible"})
            continue
        arrival, leave, how = passage(path, info, load_model, stop_event)
        start, end, lead = auto_cut(i, arrival, leave, info["duration"], margin_before, margin_after, intro_max)
        out.append({"path": str(path), "duration": round(info["duration"], 3),
                    "arrival": None if arrival is None else round(arrival, 3),
                    "leave": None if leave is None else round(leave, 3), "how": how,
                    "start": round(start, 3), "end": round(end, 3)})
    return out


# ── Montage ──────────────────────────────────────────────────────────────────
class _HardwareFailed(Exception):
    pass


class _FastFailed(Exception):
    pass


def build_auto_montage(items, metadata, out_path, model_path, margin_before=2.0, margin_after=2.0,
                       intro_max=7.0, on_event=None, stop_event=None, mode="rapide") -> bool:
    """Monte les clips dans l'ordre de `items` ([{"path", et en option
    "start", "end", "arrival" : coupe a la main}]) vers `out_path`."""
    rec = perf.Recorder()
    started = datetime.now()
    stats = {"fenetres_tri": 0, "detections": 0, "coupes_main": 0, "mode_demande": mode}
    with perf.recording(rec):
        ok, enc = _build(items, metadata, Path(out_path), model_path, margin_before, margin_after,
                         intro_max, on_event, stop_event, stats, mode if mode in MODES else "rapide")
    _save_measures(rec, started, items, out_path, ok, on_event,
                   {"margin_before": margin_before, "margin_after": margin_after, "intro_max": intro_max,
                    "modele": Path(model_path).name, "encodeur": enc, "analyse_ips": SCAN_FPS, **stats})
    return ok


def _manual_cut(index, item, duration, intro_max):
    """Coupe reglee a la main : bornee a la video ; carte du 1er clip jusqu'a
    l'arrivee de la voiture si on la connait."""
    try:
        start, end = float(item["start"]), float(item["end"])
    except (KeyError, TypeError, ValueError):
        return None
    start = min(max(0.0, start), max(0.0, duration - MIN_CLIP))
    end = min(max(start + MIN_CLIP, end), duration) if duration else max(start + MIN_CLIP, end)
    lead = 0.0
    if index == 1:
        arrival = item.get("arrival")
        lead = (arrival - start) if isinstance(arrival, (int, float)) else (end - start) / 3
        lead = min(max(0.0, lead), intro_max, end - start)
    return start, end, lead


def _build(items, metadata, out, model_path, margin_before, margin_after, intro_max,
           on_event, stop_event, stats, mode):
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
         (f", encodage {ENCODER_LABELS.get(enc, enc)}." if enc else " : vidéo copiée, bords réencodés pour les fondus."))

    work = Path(tempfile.mkdtemp(prefix="lincea_montage_"))
    model = {}
    windows = {}   # i -> (debut, fin, carte, provenance) : calcule une fois, meme si on recommence

    def load_model():
        if "m" not in model:
            with perf.stage("chargement_yolo"):
                from ultralytics import YOLO
                model["m"] = YOLO(str(model_path))
        return model["m"]

    try:
        # Fenetres de tous les clips d'abord (lisibles : on saute les autres).
        order = []
        for i, item in enumerate(items, start=1):
            if stopped():
                emit("auto_stopped")
                return False, enc
            info, name = infos[i - 1], Path(item["path"]).name
            if not info:
                emit("auto_step", message=f"  {name} illisible, ignoré.")
                continue
            dur = info["duration"]
            cut = _manual_cut(len(order) + 1, item, dur, intro_max) if "start" in item else None
            if cut is not None:
                stats["coupes_main"] += 1
                windows[i] = (*cut, "coupe à la main")
            else:
                if sort_window(item["path"], dur) is None:
                    emit("auto_step", index=len(order) + 1, total=total, message=f"Analyse {i}/{total} : {name}")
                arrival, leave, how = passage(item["path"], info, load_model, stop_event)
                if stopped():
                    emit("auto_stopped")
                    return False, enc
                stats["fenetres_tri" if how == "tri" else "detections"] += 1
                if how == "non détecté":
                    emit("auto_step", message=f"  (voiture non détectée dans {name}, clip gardé entier)")
                label = {"tri": "passage repris du tri", "détecté": "passage détecté"}.get(how, "clip entier")
                windows[i] = (*auto_cut(len(order) + 1, arrival, leave, dur, margin_before, margin_after,
                                        intro_max), label)
            order.append(i)
        if not order:
            emit("montage_error", message="Aucun segment exploitable.")
            return False, enc

        while True:
            for f in list(work.glob("*")):
                f.unlink(missing_ok=True)
            try:
                ok, junction = _render(items, infos, order, windows, metadata, out, work, mode, enc,
                                       emit, stopped, total)
                if ok is None:
                    emit("auto_stopped")
                    return False, enc
                if ok and mode == "rapide" and junction is not None \
                        and not decodes_cleanly(out, junction - 1.0, 2.0):
                    raise _FastFailed("raccord illisible")
                break
            except _HardwareFailed:
                # Pilote absent ou capricieux : tout est refait en x264, pour que les
                # morceaux soient identiques (sinon l'assemblage sans reencodage casse).
                log.warning("Encodeur %s en echec pendant le montage : retour a libx264", enc)
                emit("auto_step", message="Encodage matériel indisponible : passage en encodage logiciel.")
                enc = "libx264"
            except _FastFailed as exc:
                log.warning("Mode rapide impossible (%s) : retour au mode compact", exc)
                emit("auto_step", message=f"Mode rapide impossible ({exc}) : passage en mode compact.")
                mode = "compact"
                with perf.stage("choix_encodeur"):
                    enc = pick_encoder()
            out.unlink(missing_ok=True)

        stats["mode"] = mode
        emit("auto_done", output=str(out), ok=ok)
        return ok, enc
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _render(items, infos, order, windows, metadata, out, work, mode, enc, emit, stopped, total):
    """Rend le film. Renvoie (ok, instant du 1er raccord encode -> copie) ;
    (None, None) si arrete. Leve _FastFailed / _HardwareFailed."""
    compact = mode == "compact"
    ref = infos[order[0] - 1]
    w, h = (TARGET_W, TARGET_H) if compact else (ref["width"], ref["height"])
    fps = TARGET_FPS if compact else fps_value(ref.get("fps"))
    if fps <= 0:
        raise _FastFailed("cadence inconnue")
    card_png = work / "carte.png"
    with perf.stage("titre"):
        card.render(metadata, card_png, w, h)

    parts, audio_clips, junction, film_t = [], [], None, 0.0
    for n, i in enumerate(order, start=1):
        if stopped():
            return None, None
        item, info = items[i - 1], infos[i - 1]
        clip, name = item["path"], Path(item["path"]).name
        start, end, lead, how = windows[i]
        first, last = n == 1, n == len(order)
        fade_in = FADE_FILM_IN if first else FADE_JOIN
        fade_out = FADE_FILM_OUT if last else FADE_JOIN
        emit("auto_step", index=n, total=len(order), message=f"Clip {n}/{len(order)} : {name} ({how})")

        if compact:
            plan = [("enc", start, end)]
        else:
            with perf.stage("cles"):
                points, reordered = scan_packets(clip)
            keys, dts_of = [p for p, _d in points], dict(points)
            if not keys:
                raise _FastFailed(f"images clés illisibles dans {name}")
            if reordered:
                raise _FastFailed(f"{name} contient des images B : copie à l'image près non garantie")
            plan = fast_plan(start, end, keys, max(fade_in, lead if first else 0.0) + 0.05, fade_out + 0.05)

        clip_frames = 0
        for k, (kind, a, b) in enumerate(plan):
            seg = work / f"p{n:03d}_{k}.ts"
            if kind == "copy":
                want = round((b - a) * fps)
                with perf.stage("copie"):
                    ok = copy_part(clip, a, dts_of[a], want, seg)
                if not ok or frame_count(seg) != want:
                    raise _FastFailed(f"copie de {name}")
                perf.count("secondes_copiees", round(want / fps, 2))
            else:
                head, tail = k == 0, k == len(plan) - 1
                with perf.stage("ffmpeg_segments" if compact else "encodage_bords"):
                    ok = encode_part(clip, a, b, info, seg, compact=compact, enc=enc,
                                     fade_in=fade_in if head else 0.0, fade_out=fade_out if tail else 0.0,
                                     card_png=card_png if (first and head) else None, lead=lead)
                if not ok:
                    if compact and enc != "libx264":
                        raise _HardwareFailed
                    if not compact:
                        raise _FastFailed(f"encodage des bords de {name}")
                    emit("auto_step", message=f"  échec sur {name}")
                    break
            frames = frame_count(seg)
            if frames <= 0:
                if not compact:
                    raise _FastFailed(f"morceau vide ({name})")
                if enc != "libx264":
                    raise _HardwareFailed
                emit("auto_step", message=f"  échec sur {name}")
                break
            parts.append((seg, frames / fps))
            clip_frames += frames
            if first and kind == "enc" and k == 0 and len(plan) > 1:
                junction = film_t + frames / fps
        if clip_frames:
            dur = clip_frames / fps
            audio_clips.append((clip, start, dur, bool(info.get("audio"))))
            film_t += dur
            perf.count("secondes_montees", round(dur, 2))

    if not parts:
        emit("montage_error", message="Aucun segment exploitable.")
        return False, None
    emit("auto_step", message="Son : volume égalisé et fondus…")
    with perf.stage("son"):
        if not build_audio(audio_clips, work / "son.m4a"):
            if not compact:
                raise _FastFailed("son")
            emit("montage_error", message="Le son du montage n'a pas pu être créé.")
            return False, None
    emit("auto_step", message="Assemblage final…")
    with perf.stage("ffmpeg_assemblage"):
        ok = concat_video(parts, work / "video.mp4") and mux(work / "video.mp4", work / "son.m4a", out)
    if not ok and not compact:
        raise _FastFailed("assemblage")
    return ok, junction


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
            f"({params['fenetres_tri']} passage(s) repris du tri, {params['detections']} détecté(s), "
            f"{params['coupes_main']} coupé(s) à la main)")})
