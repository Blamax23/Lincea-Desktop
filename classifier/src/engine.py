import os
os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"

import re
import csv
import json
import shutil
import tempfile
import subprocess
from pathlib import Path
from time import perf_counter
from threading import Event
from typing import Callable, Optional

import cv2
from paddleocr import PaddleOCR
from ultralytics import YOLO

from fftools import FFMPEG, ffmpeg_available
from log_setup import get_logger

log = get_logger("engine")

def _select_device():
    """Choisit le meilleur device pour YOLO sans rien changer au modèle.
    Renvoie (device, half) où half=FP16 (gain ~2x sur GPU NVIDIA, sans perte
    de précision notable). Sur CPU, FP16 n'aide pas -> half=False.
    """
    try:
        import torch
        if torch.cuda.is_available():
            return 0, True  # GPU NVIDIA
        mps = getattr(getattr(torch, "backends", None), "mps", None)
        if mps is not None and mps.is_available():
            return "mps", False  # Apple Silicon
    except Exception:
        pass
    return "cpu", False


def _find_exported_model(model_file: Path):
    """Cherche une version EXPORTÉE (compilée) du modèle à côté du .pt.
    Même réseau, mêmes poids -> précision identique, mais inférence beaucoup
    plus rapide (CoreML/Neural Engine sur Mac, OpenVINO sur CPU Intel, ONNX).

    Renvoie (chemin_modele, imgsz_baked) ou (None, None) si absent.
    Un fichier sidecar  <stem>.export.json  indique l'imgsz figé à l'export.
    """
    stem = model_file.with_suffix("")
    sidecar = Path(str(stem) + ".export.json")
    candidates = [
        Path(str(stem) + ".mlpackage"),       # CoreML (Mac)
        Path(str(stem) + "_openvino_model"),  # OpenVINO (CPU Intel)
        Path(str(stem) + ".onnx"),            # ONNX (portable)
    ]
    for cand in candidates:
        if cand.exists():
            imgsz = None
            if sidecar.is_file():
                try:
                    import json as _json
                    imgsz = _json.loads(sidecar.read_text()).get("imgsz")
                except Exception:
                    imgsz = None
            return cand, imgsz
    return None, None


def _device_label(device) -> str:
    if device == 0:
        try:
            import torch
            return f"GPU NVIDIA ({torch.cuda.get_device_name(0)})"
        except Exception:
            return "GPU NVIDIA"
    if device == "mps":
        return "GPU Apple (MPS)"
    return "CPU"


from rallye_common import (VALID_NUMBER_REGEX, VIDEO_EXTENSIONS, PHOTO_EXTENSIONS,
                           normalize_number as normalize_text, is_valid_number)

NO_RESULT_FOLDER = "_SANS_RESULTAT"
DOUBT_FOLDER = "_A_VERIFIER"

# Poids du vote (non exposés à l'utilisateur, valeurs éprouvées)
VOTE_CONSENSUS_WEIGHT = 1.0
VOTE_CONF_WEIGHT = 0.5
VOTE_FORMAT_BONUS = 1.5
VOTE_STARTLIST_BONUS = 3.0
# Malus quand une liste de depart est fournie et que le numero n'y figure pas :
# un panneau ("26") ou un sponsor ("IGOL"->"100L") qui n'est pas un engage est
# fortement deprecie au profit du vrai numero (lui present dans la liste).
VOTE_NONLIST_PENALTY = 4.0
# Plafond du consensus : borne haute pour qu'un faux positif persistant ne domine
# pas a l'infini. Mais il doit rester ASSEZ HAUT pour laisser un vrai numero vu
# 100x ecraser un mauvais vu 14x (les panneaux sont desormais geres en amont par
# le modele YOLO entraine sur des negatifs).
VOTE_CONSENSUS_CAP = 30
# Poids de la confiance de detection YOLO dans le score global d'une lecture
# (en plus de la confiance OCR elle-meme + bonus format/startlist).
VOTE_YOLO_CONF_WEIGHT = 0.6

# ── Pretraitement des crops avant OCR (build_ocr_variants) ─────────────────────
OCR_MIN_CROP_PX = 3           # crop plus petit dans un sens -> rejete (degenere)
OCR_MAX_BBOX_RATIO = 20       # ratio largeur/hauteur au-dela -> bbox aberrante
# Upscale adaptatif : on vise une dimension mini ~160px (optimal PP-OCRv4).
# Crucial pour les petits crops (numero lointain ~30px), sinon l'etage de
# detection de PaddleOCR ne trouve aucune zone de texte -> 0 lecture.
OCR_UPSCALE_TARGET_PX = 160.0
OCR_UPSCALE_MIN_SCALE = 2.0
OCR_UPSCALE_MAX_SCALE = 6.0
OCR_PAD_MIN_PX = 8            # marge mini autour du crop redimensionne
OCR_PAD_RATIO = 0.12          # marge = max(OCR_PAD_MIN_PX, ratio * plus petit cote)
OCR_CLAHE_CLIP_LIMIT = 3.0
OCR_CLAHE_TILE_GRID = (8, 8)
OCR_ADAPTIVE_THRESH_BLOCK = 31
OCR_ADAPTIVE_THRESH_C = 5

# ── Fusion des passages (_merge_passages) ───────────────────────────────────────
# Fenetre de fusion = max(passage_gap_seconds * PASSAGE_MERGE_GAP_MULTIPLIER,
# PASSAGE_MERGE_MIN_WINDOW_SEC) : au moins ce plancher meme si l'ecart entre
# passages configure est tres petit.
PASSAGE_MERGE_GAP_MULTIPLIER = 3.0
PASSAGE_MERGE_MIN_WINDOW_SEC = 4.0
# Fusion de fragments PORTANT LE MEME NUMERO au-dela de la fenetre ci-dessus
# (voir _merge_distant_same_number) : rattrape une occlusion plus longue que
# la fenetre standard (voiture masquee par un batiment, un panneau...) sans
# fusionner deux VRAIS passages distincts du meme numero (boucle de stage,
# camera fixe revisitee) - au-dela de ce delai on suppose que c'est un second
# passage reel.
SAME_NUMBER_MERGE_MAX_GAP_SECONDS = 30.0
# Early-accept : on arrete l'OCR d'un passage des qu'un numero est sur. Criteres
# stricts pour ne court-circuiter QUE les cas evidents (les ambigus continuent).
EARLY_ACCEPT_MIN_CANDIDATES = 5     # nb mini de crops lus avant d'autoriser l'arret
EARLY_ACCEPT_MIN_FRAMES = 4         # le leader doit etre vu sur >= N frames
EARLY_ACCEPT_MIN_CONF = 0.90        # avec une confiance moyenne >= ce seuil


# ── Helpers OCR / numéros ──────────────────────────────────────────────────────
# normalize_text (alias de rallye_common.normalize_number) et is_valid_number
# sont importes en haut du fichier - seule source de verite, partagee avec
# review_ai.py et build_yolo_dataset.py.


def laplacian_sharpness(image) -> float:
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def load_startlist(path: Optional[str]):
    if not path:
        return None
    p = Path(path)
    if not p.exists():
        return None
    with open(p, newline="", encoding="utf-8") as f:
        raw = f.read()
    numbers = set()
    for token in re.split(r"[\s,;]+", raw):
        norm = normalize_text(token)
        if norm and is_valid_number(norm):
            numbers.add(norm)
    return numbers or None


def _make_ocr_tmp_path() -> Path:
    """Fichier temporaire UNIQUE pour l'OCR (scratch : une variante d'image
    y est ecrite avant chaque appel PaddleOCR, qui exige un chemin fichier).

    Avant : un nom fixe (_tmp_ocr.jpg) DANS le dossier de sortie -> deux runs
    concurrents sur le meme dossier (deux instances de l'app, ou un tri qui
    tourne pendant qu'une Review IA travaille encore dessus) pouvaient lire
    l'image que l'autre est en train d'ecrire -> lecture corrompue, silencieuse.
    tempfile.mkstemp() garantit un nom unique au niveau OS, dans le dossier
    temporaire systeme (pas le dossier de sortie) -> plus de collision possible.
    """
    fd, path = tempfile.mkstemp(suffix=".jpg", prefix="rallye_ocr_")
    os.close(fd)
    return Path(path)


def build_ocr_variants(crop, fast=False):
    h, w = crop.shape[:2]
    # Garde-fou : un crop vide ou a ratio extreme (ex. 200x2) fait crasher Paddle
    # ("Tensor holds no memory"). On rejette / on assainit avant tout traitement.
    if h < OCR_MIN_CROP_PX or w < OCR_MIN_CROP_PX:
        return []
    ratio = max(h, w) / max(1, min(h, w))
    if ratio > OCR_MAX_BBOX_RATIO:  # bbox aberrante, pas un numero exploitable
        return []
    scale = min(OCR_UPSCALE_MAX_SCALE,
               max(OCR_UPSCALE_MIN_SCALE, OCR_UPSCALE_TARGET_PX / max(1, min(h, w))))
    resized = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    # Marge autour du crop : le texte colle souvent au bord, ce qui fait echouer
    # la detection. Une bordure (par replication) lui donne de l'air.
    pad = max(OCR_PAD_MIN_PX, int(min(resized.shape[:2]) * OCR_PAD_RATIO))
    resized = cv2.copyMakeBorder(resized, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
    # CLAHE : récupère les numéros au soleil / faible contraste local
    clahe = cv2.createCLAHE(clipLimit=OCR_CLAHE_CLIP_LIMIT,
                            tileGridSize=OCR_CLAHE_TILE_GRID).apply(gray)
    # Seuil adaptatif : robuste aux reflets et à l'éclairage non uniforme
    adaptive = cv2.adaptiveThreshold(clahe, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                     cv2.THRESH_BINARY,
                                     OCR_ADAPTIVE_THRESH_BLOCK, OCR_ADAPTIVE_THRESH_C)
    # Mode rapide : 2 variantes au lieu de 4 (gray + seuil adaptatif) -> ~2x moins d'OCR.
    if fast:
        return [("gray", gray), ("adaptive", adaptive)]
    # Otsu : seuil global, bon sur les plaques bien contrastées.
    _, otsu = cv2.threshold(cv2.equalizeHist(gray), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return [("gray", gray), ("otsu", otsu), ("clahe", clahe), ("adaptive", adaptive)]


def combine_ocr_reading(res):
    """Reconcatene les boites texte d'un crop en UNE lecture, ordonnee gauche->droite.

    PaddleOCR segmente souvent un numero a chiffres espaces en plusieurs boites
    ("1","2","6" au lieu de "126"). Le crop etant deja le numero localise par YOLO,
    tout le texte qu'il contient appartient au meme nombre : on le fusionne.
    Retourne (texte_concatene, score_moyen) ou None.
    """
    texts = res.get("rec_texts") or []
    scores = res.get("rec_scores") or []
    if not texts:
        return None
    boxes = (res.get("rec_polys") or res.get("dt_polys")
             or res.get("rec_boxes") or res.get("boxes"))

    def left_x(b):
        try:
            pts = list(b)
            if pts and hasattr(pts[0], "__len__"):
                return min(float(p[0]) for p in pts)   # polygone [[x,y],...]
            return float(pts[0])                         # bbox [x1,y1,x2,y2]
        except Exception:
            return 0.0

    order = list(range(len(texts)))
    if boxes is not None and len(boxes) == len(texts):
        order.sort(key=lambda i: left_x(boxes[i]))

    combined = "".join(str(texts[i]) for i in order)
    score = (sum(float(s) for s in scores) / len(scores)) if scores else 0.0
    return combined, score


def _rec_field(r, keys):
    """Lit un champ d'un resultat PaddleOCR (dict ou objet), de facon defensive."""
    for k in keys:
        try:
            if isinstance(r, dict):
                if k in r:
                    return r[k]
            else:
                return r[k]
        except Exception:
            pass
        v = getattr(r, k, None)
        if v is not None:
            return v
    return None


def _run_ocr(ocr, cfg, tmp_path):
    """Retourne [(texte_brut, score)] pour l'image tmp_path.

    Reconnaissance seule (si activee) : saute l'etage de DETECTION de PaddleOCR
    (inutile, le crop EST deja le numero) -> ~2x plus rapide. Repli automatique
    sur l'OCR complet si la reco seule ne renvoie rien.
    """
    rec = cfg.get("rec_predictor")
    if cfg.get("recognition_only") and rec is not None:
        try:
            out = []
            for r in rec.predict(input=str(tmp_path)) or []:
                txt = _rec_field(r, ("rec_text", "text"))
                sc = _rec_field(r, ("rec_score", "score"))
                if txt:
                    out.append((str(txt), float(sc or 0.0)))
            if out:
                return out
        except Exception:
            pass  # repli sur OCR complet
    out = []
    try:
        for res in ocr.predict(input=str(tmp_path)):
            combined = combine_ocr_reading(res)
            if combined is not None:
                out.append(combined)
    except Exception:
        # Paddle peut lever (ex. "Tensor holds no memory" sur un crop degenere).
        # On ignore cette lecture plutot que de faire planter tout le traitement.
        return []
    return out


def _early_accept_ready(number_stats, startlist):
    """Vrai si le leader actuel est SUR (cas evident) -> on peut arreter l'OCR."""
    if not number_stats:
        return False
    ranked = sorted(number_stats.items(), key=lambda kv: len(kv[1]["frames"]), reverse=True)
    _, stat = ranked[0]
    if not stat["valid_format"]:
        return False
    distinct = len(stat["frames"])
    avg = stat["sum_conf"] / stat["n_reads"] if stat["n_reads"] else 0.0
    # Un numero confirme par la startlist : on relache un peu les seuils.
    if startlist and stat["in_startlist"] and distinct >= 2 and avg >= 0.85:
        return True
    if distinct < EARLY_ACCEPT_MIN_FRAMES or avg < EARLY_ACCEPT_MIN_CONF:
        return False
    # Dominance : pas de concurrent serieux (sinon = cas ambigu, on continue).
    runner = len(ranked[1][1]["frames"]) if len(ranked) > 1 else 0
    if runner >= 2 and distinct < 2 * runner:
        return False
    return True


def format_elapsed(seconds: float) -> str:
    minutes = int(seconds // 60)
    secs = seconds % 60
    return f"{minutes:02d}:{secs:05.2f}"


def format_timecode(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    return f"{h:02d}h{m:02d}m{s:02d}s"


def _dedupe_dest_path(dest: Path) -> Path:
    """Renvoie un chemin disponible dans le meme dossier que `dest` : si le nom
    est deja pris, essaie `<nom>_2<ext>`, `_3`, etc.

    Sert a ecrire les vidéos/photos SOURCE (nom brut conserve, pas de fusion
    multi-frames possible ici) : deux fichiers venant de cartes SD/GoPro
    differentes qui redemarrent leur numerotation (ex: GOPR0001.MP4) peuvent
    tomber dans le meme dossier de sortie. Sans ca, `shutil.copy`/`shutil.move`
    ecrasent silencieusement le premier fichier par le second (perte
    definitive si "Deplacer" est active, puisque l'original est deja parti)."""
    if not dest.exists():
        return dest
    stem, suffix, parent = dest.stem, dest.suffix, dest.parent
    n = 2
    while True:
        candidate = parent / f"{stem}_{n}{suffix}"
        if not candidate.exists():
            return candidate
        n += 1


def extract_clip(src_path: str, start_sec: float, duration_sec: float, out_path: str) -> bool:
    """Découpe un clip via ffmpeg (copie de flux rapide, ré-encodage en secours)."""
    fast = [
        FFMPEG, "-y", "-ss", f"{start_sec:.3f}", "-i", src_path,
        "-t", f"{duration_sec:.3f}", "-c", "copy",
        "-avoid_negative_ts", "make_zero", out_path,
    ]
    if subprocess.run(fast, capture_output=True).returncode == 0 and os.path.exists(out_path):
        return True
    reencode = [
        FFMPEG, "-y", "-ss", f"{start_sec:.3f}", "-i", src_path,
        "-t", f"{duration_sec:.3f}", "-c:v", "libx264", "-preset", "veryfast",
        "-c:a", "aac", out_path,
    ]
    return subprocess.run(reencode, capture_output=True).returncode == 0 and os.path.exists(out_path)


# ── Décision d'un passage (vote multi-frames) ──────────────────────────────────
def _pool_candidates(passage_candidates, cfg, debug=False):
    """Selectionne et ordonne les crops a soumettre a l'OCR pour un passage.

    1) Filtre par nettete (repli sur tous les candidats si aucun n'atteint
       le seuil - mieux vaut lire du flou que ne rien lire).
    2) Garde jusqu'a 2 boxes par frame (numero ET sponsor eventuel, sinon on
       risque de ne lire que le sponsor).
    3) Sous-echantillonne UNIFORMEMENT dans le temps plutot que par
       "meilleure nettete x confiance" : un sticker/sponsor tres net peut
       sinon monopoliser le top analyse alors que le VRAI numero, vu sur
       bien plus de frames mais un peu moins net, se ferait exclure. Le
       reste du vote (consensus par nombre de frames) suppose que la
       MAJORITE des frames lues appartient au vrai numero.
    """
    sharp = [c for c in passage_candidates if c["sharpness"] >= cfg["sharpness_min"]]
    if not sharp:
        sharp = passage_candidates

    by_frame = {}
    for c in sharp:
        by_frame.setdefault(c["frame_index"], []).append(c)
    pooled = []
    for boxes in by_frame.values():
        boxes.sort(key=lambda c: (c["yolo_conf"], c["area"]), reverse=True)
        pooled.extend(boxes[:2])

    pooled.sort(key=lambda c: (c["frame_index"], -c["yolo_conf"]))
    limit = 60 if debug else cfg["top_k_candidates"]
    if len(pooled) <= limit:
        return pooled
    step = len(pooled) / limit
    return [pooled[min(int(i * step), len(pooled) - 1)] for i in range(limit)]


def _score_number(stat, startlist):
    """Calcule le score final d'un numero candidat a partir de ses stats
    accumulees (frames vues, confiance moyenne, format, presence startlist).
    Renvoie l'entree telle qu'exposee dans `ranked` (voir _decide_passage)."""
    distinct = len(stat["frames"])
    avg_conf = stat["sum_conf"] / stat["n_reads"] if stat["n_reads"] else 0.0
    # Consensus plafonne : neutralise les faux positifs persistants (panneaux).
    eff_distinct = min(distinct, VOTE_CONSENSUS_CAP)
    # Consensus PONDERE par la confiance AU CARRE : un numero vu souvent mais lu
    # mollement (ex: "0S" 12x a 0.64) ne bat plus un numero vu moins souvent mais
    # lu parfaitement (ex: "97" 6x a 0.96). Le carre accentue les lectures sures.
    weighted_consensus = eff_distinct * (avg_conf ** 2)
    # Malus hors-liste (seulement si une liste de depart est fournie).
    nonlist_malus = VOTE_NONLIST_PENALTY if (startlist and not stat["in_startlist"]) else 0.0
    final_score = (
        weighted_consensus * VOTE_CONSENSUS_WEIGHT
        + (VOTE_FORMAT_BONUS if stat["valid_format"] else 0.0)
        + (VOTE_STARTLIST_BONUS if stat["in_startlist"] else 0.0)
        - nonlist_malus
    )
    return {
        "text": None,  # rempli par l'appelant (_rank), qui connait la cle
        "distinct_frames": distinct, "avg_conf": round(avg_conf, 4),
        "in_startlist": stat["in_startlist"], "final_score": round(final_score, 4),
    }


def _rank(number_stats, startlist):
    """Score chaque numero candidat et renvoie (winner, ranked) tries du
    meilleur au moins bon score (puis frames distinctes, puis confiance)."""
    ranked = []
    for number, stat in number_stats.items():
        entry = _score_number(stat, startlist)
        entry["text"] = number
        ranked.append(entry)
    ranked.sort(key=lambda x: (x["final_score"], x["distinct_frames"], x["avg_conf"]), reverse=True)
    winner = ranked[0] if ranked else None
    return winner, ranked


def _decide_passage(passage_candidates, ocr, startlist, cfg, tmp_path, debug=False):
    number_stats = {}
    ocr_log = {}  # debug_id -> liste des lectures OCR (mode diagnostic)
    ocr_candidates = _pool_candidates(passage_candidates, cfg, debug)

    for ci, candidate in enumerate(ocr_candidates, start=1):
        had_reading = False
        for variant_name, variant_image in build_ocr_variants(
                candidate["crop"], fast=cfg.get("fast_variants", False)):
            ok, buffer = cv2.imencode(".jpg", variant_image)
            if not ok:
                continue
            with open(tmp_path, "wb") as f:
                f.write(buffer.tobytes())

            for raw_text, score in _run_ocr(ocr, cfg, tmp_path):
                had_reading = True
                normalized = normalize_text(raw_text)
                ocr_conf = float(score)

                if debug and candidate.get("debug_id"):
                    ocr_log.setdefault(candidate["debug_id"], []).append({
                        "variant": variant_name,
                        "raw_text": raw_text,
                        "ocr_conf": round(ocr_conf, 4),
                        "normalized": normalized,
                        "valid_format": is_valid_number(normalized) if normalized else False,
                        "in_startlist": bool(startlist) and normalized in startlist,
                        "retenu": bool(normalized) and ocr_conf >= cfg["ocr_min_confidence"],
                    })

                if not normalized or ocr_conf < cfg["ocr_min_confidence"]:
                    continue

                valid_format = is_valid_number(normalized)
                in_startlist = bool(startlist) and normalized in startlist
                if startlist and cfg["startlist_strict"] and not in_startlist:
                    continue

                fb = VOTE_FORMAT_BONUS if valid_format else 0.0
                sb = VOTE_STARTLIST_BONUS if in_startlist else 0.0
                global_score = ocr_conf + candidate["yolo_conf"] * VOTE_YOLO_CONF_WEIGHT + fb + sb

                stat = number_stats.get(normalized)
                if stat is None:
                    stat = {
                        "frames": set(), "sum_conf": 0.0, "n_reads": 0,
                        "best_global": global_score, "valid_format": valid_format,
                        "in_startlist": in_startlist, "view_score": -1.0,
                        "crop": None, "crop_frame_index": None,
                        "best_ocr": ocr_conf, "best_yolo": candidate["yolo_conf"],
                    }
                    number_stats[normalized] = stat

                stat["frames"].add(candidate["frame_index"])
                stat["sum_conf"] += ocr_conf
                stat["n_reads"] += 1
                stat["valid_format"] = stat["valid_format"] or valid_format
                stat["in_startlist"] = stat["in_startlist"] or in_startlist
                if global_score > stat["best_global"]:
                    stat["best_global"] = global_score
                    stat["best_ocr"] = ocr_conf
                    stat["best_yolo"] = candidate["yolo_conf"]

                view_score = candidate["sharpness"] * ocr_conf
                if view_score > stat["view_score"]:
                    stat["view_score"] = view_score
                    stat["crop"] = candidate["crop"].copy()
                    stat["crop_frame_index"] = candidate["frame_index"]

        # En debug : tracer les crops ANALYSES MAIS VIDES (OCR n'a rien trouve,
        # typique d'un chiffre fin "1" que l'etage de detection rate).
        if debug and candidate.get("debug_id") and not had_reading:
            ocr_log.setdefault(candidate["debug_id"], []).append({
                "variant": "—", "raw_text": "", "ocr_conf": 0.0, "normalized": "",
                "valid_format": False, "in_startlist": False, "retenu": False, "vide": True,
            })

        # Arret anticipe : si le leader est deja sur, inutile de lire plus de crops.
        if (cfg.get("early_accept") and ci >= EARLY_ACCEPT_MIN_CANDIDATES
                and _early_accept_ready(number_stats, startlist)):
            break

    winner, ranked = _rank(number_stats, startlist)
    return winner, number_stats, ocr_log, ranked


def save_full_frame(video_path, frame_index, out_path) -> bool:
    """Sauvegarde l'image ENTIÈRE (pas le crop) de la frame `frame_index` d'une
    vidéo. Sert à la review IA : envoyer toute la photo évite les mauvais crops.
    """
    if not frame_index or frame_index <= 0:
        return False
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return False
    try:
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(frame_index) - 1))
        ok, frame = cap.read()
        if ok and frame is not None:
            cv2.imwrite(str(out_path), frame)
            return True
    except Exception:
        log.exception("Echec sauvegarde frame complete %s (video=%s, frame=%s)",
                      out_path, video_path, frame_index)
    finally:
        cap.release()
    return False


def _process_passage(passage_candidates, passage_idx, fps, base_name, output_path, ocr, startlist, cfg, tmp_path, debug=False):
    if not passage_candidates:
        return None

    start_frame = min(c["frame_index"] for c in passage_candidates)
    end_frame = max(c["frame_index"] for c in passage_candidates)
    start_sec = start_frame / fps if fps else 0.0
    end_sec = end_frame / fps if fps else 0.0
    timecode = format_timecode(start_sec)

    winner, number_stats, ocr_log, ranked = _decide_passage(
        passage_candidates, ocr, startlist, cfg, tmp_path, debug=debug)

    summary = {
        "passage_index": passage_idx,
        "start_sec": round(start_sec, 3),
        "end_sec": round(end_sec, 3),
        "timecode": timecode,
        "file_stem": f"{base_name}_p{passage_idx:02d}_{timecode}",
        "detected_number": None,
    }

    if debug:
        summary["debug"] = {
            "passage_index": passage_idx,
            "timecode": timecode,
            "winner": winner,
            "ranked": ranked,
            "candidates": [
                {
                    "debug_id": c.get("debug_id"),
                    "crop_file": c.get("debug_file"),
                    "frame_index": c["frame_index"],
                    "bbox": c["bbox"],
                    "yolo_conf": round(c["yolo_conf"], 4),
                    "area": c["area"],
                    "sharpness": round(c["sharpness"], 2),
                    "ocr": ocr_log.get(c.get("debug_id"), []),
                }
                for c in sorted(passage_candidates,
                                key=lambda x: (x["frame_index"], -x["yolo_conf"]))
            ],
        }

    # Un vrai numero de rallye contient au moins un chiffre et respecte le format
    # (^\d{1,3}[A-Z]?$). Si le meilleur candidat est du bruit OCR ("CJU", "M", "RR",
    # "L"...), on ne cree pas de dossier bidon : le passage est traite comme illisible
    # (sauf s'il figure dans la liste de depart, qui fait autorite).
    if winner is not None and not (is_valid_number(winner["text"]) or winner["in_startlist"]):
        winner = None

    if winner is None:
        # YOLO a vu quelque chose mais l'OCR est illisible. On N'ECRIT RIEN ici :
        # la decision (absorber dans un passage voisin, ou creer une entree
        # _ILLISIBLE) se prend APRES fusion, dans la boucle principale.
        best = max(passage_candidates, key=lambda c: c["sharpness"] * c["yolo_conf"], default=None)
        if best is not None:
            summary["illegible"] = True
            summary["crop_img"] = best["crop"]
            summary["best_frame_index"] = best["frame_index"]
        return summary

    stat = number_stats[winner["text"]]
    result = winner["text"]
    reliable = (winner["distinct_frames"] >= cfg["min_distinct_frames"]) or winner["in_startlist"]
    # Pas d'ecriture ici : on garde le crop, le dossier est cree apres fusion.
    summary.update({
        "detected_number": result,
        "reliable": reliable,
        "distinct_frames": winner["distinct_frames"],
        "avg_conf": winner["avg_conf"],
        "in_startlist": winner["in_startlist"],
        "crop_img": stat["crop"],
        "best_frame_index": stat.get("crop_frame_index"),
    })
    return summary


# ── Reprise (checkpoint) & recap CSV ───────────────────────────────────────────
PROGRESS_FILE = "_PROGRESS.json"
RECAP_FILE = "_RECAP.csv"
_RECAP_HEADER = ["Numéro", "Fiable", "Vidéo source", "Timecode",
                 "Début (s)", "Fin (s)", "Dossier", "Clip généré", "Statut"]


def load_progress(output_dir) -> dict:
    """Charge la memoire des videos deja traitees (pour reprendre apres un arret)."""
    p = Path(output_dir) / PROGRESS_FILE
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            log.exception("Progres illisible (%s) - reprise repartira de zero", p)
            return {}
    return {}


def save_progress(output_dir, done_map) -> None:
    p = Path(output_dir) / PROGRESS_FILE
    try:
        p.write_text(json.dumps(done_map, ensure_ascii=False, indent=2, default=str),
                     encoding="utf-8")
    except Exception:
        log.exception("Echec ecriture progres (%s) - une interruption ici "
                      "retraitera tout depuis le debut", p)


def write_recap_csv(output_dir, done_map) -> Optional[str]:
    """Ecrit _RECAP.csv (numero -> video/timecode/dossier/clip) depuis la memoire
    de progression. utf-8-sig + ';' pour un double-clic direct dans Excel FR."""
    recap = Path(output_dir) / RECAP_FILE
    try:
        with open(recap, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(_RECAP_HEADER)
            for rel, rec in sorted(done_map.items()):
                status = rec.get("status", "")
                passages = rec.get("passages") or []
                if not passages:
                    w.writerow(["", "", rel, "", "", "", "", "", status])
                    continue
                for p in passages:
                    w.writerow([
                        p.get("number") or "illisible",
                        "oui" if p.get("reliable") else "non",
                        rel,
                        p.get("timecode") or "",
                        p.get("start_sec", ""),
                        p.get("end_sec", ""),
                        p.get("folder") or "",
                        p.get("clip") or "",
                        status,
                    ])
        return str(recap)
    except Exception:
        return None


def export_recap_from_folder(output_dir) -> Optional[str]:
    """Regenere _RECAP.csv depuis l'ETAT ACTUEL des dossiers de sortie (donc en
    tenant compte des corrections manuelles faites dans l'onglet Vérifier).
    Les timecodes connus sont recuperes depuis _PROGRESS.json quand c'est possible.
    """
    out = Path(output_dir)
    if not out.is_dir():
        return None
    prog = load_progress(out)
    # Index timecode : nom de fichier (stem) -> timecode, via les clips memorises.
    tc_by_stem = {}
    for _rel, rec in prog.items():
        for p in rec.get("passages") or []:
            clip = p.get("clip")
            if clip:
                tc_by_stem[Path(clip).stem] = p.get("timecode") or ""

    special = {NO_RESULT_FOLDER, DOUBT_FOLDER, "_DEBUG"}

    def media_files(folder: Path):
        for f in sorted(folder.iterdir()):
            if f.is_file() and f.suffix.lower() in VIDEO_EXTENSIONS:
                yield f

    rows = []
    # 1) Dossiers de numeros FIABLES (au premier niveau).
    for child in sorted(out.iterdir()):
        if not child.is_dir() or child.name in special or child.name.startswith("_"):
            continue
        for f in media_files(child):
            rows.append([child.name, "oui", f.name, tc_by_stem.get(f.stem, ""),
                         str(child), "fiable"])

    # 2) _A_VERIFIER : numeros douteux + illisibles.
    doubt = out / DOUBT_FOLDER
    if doubt.is_dir():
        for sub in sorted(doubt.iterdir()):
            if not sub.is_dir():
                continue
            if sub.name == "_ILLISIBLE":
                for vsub in sorted(sub.iterdir()):
                    if vsub.is_dir():
                        for f in media_files(vsub):
                            rows.append(["illisible", "non", f.name,
                                         tc_by_stem.get(f.stem, ""), str(vsub), "à vérifier"])
            else:
                for f in media_files(sub):
                    rows.append([sub.name, "non", f.name, tc_by_stem.get(f.stem, ""),
                                 str(sub), "à vérifier"])

    # 3) _SANS_RESULTAT.
    nores = out / NO_RESULT_FOLDER
    if nores.is_dir():
        for f in media_files(nores):
            rows.append(["", "non", f.name, "", str(nores), "sans résultat"])

    recap = out / RECAP_FILE
    try:
        with open(recap, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh, delimiter=";")
            w.writerow(["Numéro", "Fiable", "Fichier", "Timecode", "Dossier", "Statut"])
            w.writerows(rows)
        return str(recap)
    except Exception:
        return None


# ── Chargement YOLO + OCR (partagé vidéo/photo) ────────────────────────────────
def _load_yolo_and_ocr(model_file, ocr_choice, recognition_only, cfg, emit):
    """Charge le modele YOLO (+ device/acceleration) et l'OCR PaddleOCR.
    Renvoie (model, infer_kwargs, ocr, yolo_imgsz_override).
    yolo_imgsz_override n'est pas None que si un modele EXPORTE (imgsz fige) est utilise.
    """
    emit("info", message="Chargement YOLO...")
    yolo_device, yolo_half = _select_device()
    exported, baked_imgsz = _find_exported_model(model_file)
    use_exported = exported is not None
    yolo_imgsz_override = None
    if use_exported:
        model = YOLO(str(exported))
        if baked_imgsz:
            yolo_imgsz_override = int(baked_imgsz)
        # Un modèle compilé gère lui-même sa précision/device.
        yolo_half = False
        yolo_device = None
        emit("info", message=f"⚡ Modèle accéléré : {exported.name} "
                             f"(imgsz {yolo_imgsz_override}) — précision identique, beaucoup plus rapide")
    else:
        model = YOLO(str(model_file))
        emit("info", message=f"YOLO tourne sur : {_device_label(yolo_device)}"
                             + (" (FP16)" if yolo_half else ""))
    if (not use_exported) and yolo_device == "cpu":
        emit("info", message="⚠️ CPU détecté : la haute résolution sera lente. "
                             "GPU NVIDIA + torch CUDA = 10-50x plus rapide (voir doc).")
    # kwargs d'inference YOLO : on ne passe 'device'/'half' que s'ils servent
    # (half est deprecie cote ultralytics et logge un warning a chaque appel
    # meme a False -> on l'omet sauf sur GPU NVIDIA ou il apporte vraiment ~2x).
    infer_kwargs = {}
    if yolo_device is not None:
        infer_kwargs["device"] = yolo_device
    if yolo_half:
        infer_kwargs["half"] = True

    emit("info", message="Chargement OCR...")
    # Choix de l'OCR. "mobile" (defaut) = rapide ; "server" = plus precis mais
    # ~3-4x plus lent sur CPU. (Le Vision LLM sera branche ici plus tard.)
    if ocr_choice == "server":
        det_name, rec_name = "PP-OCRv5_server_det", "PP-OCRv5_server_rec"
    else:
        det_name, rec_name = "PP-OCRv5_mobile_det", "PP-OCRv5_mobile_rec"
    emit("info", message=f"OCR : {ocr_choice}")
    ocr = PaddleOCR(
        text_detection_model_name=det_name,
        text_recognition_model_name=rec_name,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
    )
    # Reconnaissance seule (option vitesse) : on saute l'etage de detection.
    if recognition_only:
        try:
            from paddleocr import TextRecognition
            cfg["rec_predictor"] = TextRecognition(model_name=rec_name)
            emit("info", message="Reconnaissance seule activée (OCR plus rapide).")
        except Exception as exc:
            emit("info", message=f"Reconnaissance seule indisponible ({exc}) — OCR complet utilisé.")
            cfg["recognition_only"] = False

    return model, infer_kwargs, ocr, yolo_imgsz_override


def _merge_passages(passages, passage_gap_seconds):
    """Fusionne les passages adjacents dans le temps qui sont probablement le
    meme vehicule scinde (breve perte de detection) : reunit les morceaux
    lisibles ET illisibles proches, mais ne fusionne JAMAIS deux passages
    fiables entre eux SAUF s'ils portent le MEME numero (= tres probablement
    la meme voiture, coupee par une occlusion, relue differemment de chaque
    cote). Deux fiables avec des numeros DIFFERENTS restent toujours deux
    voitures distinctes.

    Extrait de run_basic_pipeline pour etre testable isolement (pas d'IO,
    pas de dependance a cv2/YOLO/OCR - juste des dicts) ; voir test_passage_merge.py."""
    all_passages = sorted(passages, key=lambda p: p["start_sec"])

    def _keyrank(p):
        return (1 if p.get("detected_number") else 0, p.get("distinct_frames", 0))

    merge_window = max(passage_gap_seconds * PASSAGE_MERGE_GAP_MULTIPLIER,
                       PASSAGE_MERGE_MIN_WINDOW_SEC)
    fused = []
    for p in all_passages:
        if not fused:
            fused.append(p)
            continue
        prev = fused[-1]
        gap = p["start_sec"] - prev["end_sec"]
        both_reliable = prev.get("reliable", False) and p.get("reliable", False)
        prev_num, p_num = prev.get("detected_number"), p.get("detected_number")
        same_number = bool(prev_num) and bool(p_num) and prev_num == p_num
        blocked = both_reliable and not same_number
        if gap <= merge_window and not blocked:
            keep = prev if _keyrank(prev) >= _keyrank(p) else p
            keep["start_sec"] = min(prev["start_sec"], p["start_sec"])
            keep["end_sec"] = max(prev["end_sec"], p["end_sec"])
            keep["reliable"] = prev.get("reliable", False) or p.get("reliable", False)
            if keep.get("detected_number"):
                keep["distinct_frames"] = (prev.get("distinct_frames", 0)
                                           + p.get("distinct_frames", 0))
            fused[-1] = keep
        else:
            fused.append(p)
    return fused


def _merge_distant_same_number(detected_passages,
                                max_gap_seconds=SAME_NUMBER_MERGE_MAX_GAP_SECONDS):
    """Deuxieme passe, APRES _merge_passages : recolle des fragments qui portent
    le MEME numero mais que la fenetre standard de _merge_passages n'a pas reunis
    (occlusion plus longue - voiture masquee par un batiment, un autre vehicule...).

    BORNEE dans le temps (max_gap_seconds), contrairement a l'ancienne version qui
    fusionnait n'importe quels fragments de meme numero sans limite : sur une
    video longue camera fixe, un meme numero peut legitimement repasser bien
    plus tard (boucle de stage) - il ne faut pas creer un clip qui engloberait
    alors tout l'intervalle entre les deux VRAIS passages.

    N'attend QUE des passages avec un detected_number (voir l'appelant) ; trie
    par start_sec, ne regarde pour chaque numero que le fragment fusionne le
    PLUS RECENT (permet d'enchainer plusieurs occlusions successives)."""
    ordered = sorted(detected_passages, key=lambda p: p["start_sec"])
    result = []
    last_by_number = {}  # numero -> entree fusionnee la plus recente dans `result`
    for p in ordered:
        num = p["detected_number"]
        anchor = last_by_number.get(num)
        if anchor is not None and 0 <= (p["start_sec"] - anchor["end_sec"]) <= max_gap_seconds:
            anchor["start_sec"] = min(anchor["start_sec"], p["start_sec"])
            anchor["end_sec"] = max(anchor["end_sec"], p["end_sec"])
            anchor["distinct_frames"] = anchor.get("distinct_frames", 0) + p.get("distinct_frames", 0)
            anchor["reliable"] = anchor.get("reliable", False) or p.get("reliable", False)
        else:
            result.append(p)
            last_by_number[num] = p
    return result


# ── Pipeline principal ─────────────────────────────────────────────────────────
def run_basic_pipeline(
    input_dir: str,
    output_dir: str,
    model_path: str,
    frame_step: int = 3,
    target_analyze_fps: float = 0.0,
    resume: bool = True,
    yolo_conf: float = 0.20,
    yolo_imgsz: int = 512,
    copy_video_on_success: bool = True,
    sharpness_min: float = 15.0,
    min_distinct_frames: int = 2,
    ocr_min_confidence: float = 0.20,
    top_k_candidates: int = 16,
    multi_passage: bool = True,
    passage_gap_seconds: float = 2.0,
    min_passage_distinct_frames: int = 2,
    startlist_path: Optional[str] = None,
    startlist_strict: bool = False,
    video_output: bool = True,
    video_margin_seconds: float = 5.0,
    move_video: bool = False,
    ocr_choice: str = "mobile",
    early_accept: bool = False,
    fast_variants: bool = False,
    recognition_only: bool = False,
    debug: bool = False,
    on_event: Optional[Callable[[dict], None]] = None,
    stop_event: Optional[Event] = None,
) -> dict:
    input_path = Path(input_dir)
    output_path = Path(output_dir)
    model_file = Path(model_path)

    if not input_path.exists():
        raise FileNotFoundError(f"Dossier videos introuvable: {input_path}")
    if not model_file.exists():
        raise FileNotFoundError(f"Modele YOLO introuvable: {model_file}")
    output_path.mkdir(parents=True, exist_ok=True)

    # Reprise : memoire des videos deja traitees (survit a un arret/crash).
    done_map = load_progress(output_path) if resume else {}

    def record_video(rel_key, status, passages_info, elapsed_s):
        done_map[rel_key] = {
            "status": status,
            "passages": passages_info,
            "elapsed_seconds": round(elapsed_s, 2),
        }
        save_progress(output_path, done_map)

    cfg = {
        "sharpness_min": sharpness_min,
        "min_distinct_frames": min_distinct_frames,
        "ocr_min_confidence": ocr_min_confidence,
        "top_k_candidates": top_k_candidates,
        "startlist_strict": startlist_strict,
        # Leviers de vitesse (cases a cocher cote app).
        "early_accept": early_accept,
        "fast_variants": fast_variants,
        "recognition_only": recognition_only,
        "rec_predictor": None,
    }

    def emit(event_type: str, **payload) -> None:
        if on_event is not None:
            on_event({"type": event_type, **payload})

    has_ffmpeg = ffmpeg_available()
    script_start = perf_counter()

    model, infer_kwargs, ocr, yolo_imgsz_override = _load_yolo_and_ocr(
        model_file, ocr_choice, recognition_only, cfg, emit)
    if yolo_imgsz_override:
        yolo_imgsz = yolo_imgsz_override

    startlist = load_startlist(startlist_path)
    if startlist:
        emit("info", message=f"Liste d'engagés: {len(startlist)} numéros "
                             f"({'strict' if startlist_strict else 'bonus'})")
    if video_output and not has_ffmpeg:
        emit("info", message="ffmpeg absent: découpe de clips désactivée (vidéos copiées entières).")

    # Scan RÉCURSIF de toute l'arborescence d'entrée, en excluant le dossier de
    # sortie (sinon, s'il est imbriqué dans l'entrée, on re-traiterait les clips
    # déjà produits : numéros, _SANS_RESULTAT, _DEBUG, _A_VERIFIER...).
    output_resolved = output_path.resolve()
    input_resolved = input_path.resolve()
    # Si la sortie est un ANCÊTRE de l'entrée (ex: sortie choisie par erreur au-dessus
    # de l'entrée), l'exclusion ci-dessous filtrerait TOUTES les vidéos sans le dire.
    # On avertit clairement plutôt que de finir silencieusement à 0 vidéo trouvée.
    if output_resolved in input_resolved.parents or output_resolved == input_resolved:
        emit("info", message=(
            "⚠️ Le dossier de sortie contient (ou est) le dossier d'entrée -> "
            "aucune vidéo ne peut être trouvée. Choisis un dossier de sortie "
            "SÉPARÉ, qui n'est ni parent ni ancêtre du dossier d'entrée."))
    video_files = sorted(
        p for p in input_path.rglob("*")
        if p.is_file()
        and not p.name.startswith(".")          # exclut ._AppleDouble (macOS) et fichiers caches
        and p.suffix.lower() in VIDEO_EXTENSIONS
        and output_resolved not in p.resolve().parents
    )
    emit("scan_done", total_videos=len(video_files), input_dir=str(input_path))

    summary = {
        "total": len(video_files), "success": 0, "no_ocr": 0, "errors": 0,
        "passages_total": 0, "stopped": False, "elapsed_seconds": 0.0,
    }
    no_result_dir = output_path / NO_RESULT_FOLDER
    no_result_dir.mkdir(parents=True, exist_ok=True)

    skip_with = max(1, frame_step)
    skip_no = max(skip_with, 8)
    adaptive_fps = bool(target_analyze_fps and target_analyze_fps > 0)
    if adaptive_fps:
        emit("info", message=f"Échantillonnage adaptatif : ~{target_analyze_fps:g} frames "
                             f"analysées/seconde (frame_step calculé selon le fps de chaque vidéo)")
    else:
        emit("info", message=f"Échantillonnage fixe : 1 frame sur {skip_with}")

    if resume and done_map:
        emit("info", message=f"Reprise : {len(done_map)} vidéo(s) déjà traitée(s) "
                             f"seront ignorée(s). (Décoche « Reprendre » pour tout refaire.)")

    for index, video_file in enumerate(video_files, start=1):
        if stop_event is not None and stop_event.is_set():
            summary["stopped"] = True
            emit("stopped", message="Arret demande par l'utilisateur")
            break

        rel = video_file.relative_to(input_path).as_posix()
        if resume and rel in done_map:
            prev = done_map[rel]
            st = prev.get("status", "success")
            prev_pass = prev.get("passages") or []
            if st == "success":
                summary["success"] += 1
                summary["passages_total"] += len([p for p in prev_pass if p.get("number")])
            elif st in ("illegible", "no_ocr"):
                summary["no_ocr"] += 1
            elif st == "error":
                summary["errors"] += 1
            nums = ", ".join(p["number"] for p in prev_pass if p.get("number")) or None
            emit("video_done", index=index, total=len(video_files), video_name=video_file.name,
                 status=st, number=nums, passages=len(prev_pass),
                 elapsed="déjà fait", skipped=True)
            continue

        video_start = perf_counter()
        emit("video_start", index=index, total=len(video_files), video_name=video_file.name)

        cap = cv2.VideoCapture(str(video_file))
        if not cap.isOpened():
            summary["errors"] += 1
            emit("video_error", index=index, total=len(video_files),
                 video_name=video_file.name, error="Impossible d'ouvrir la video")
            continue

        fps = cap.get(cv2.CAP_PROP_FPS)
        if not fps or fps <= 0:
            fps = 25.0
        # Mode adaptatif : on vise une cadence d'analyse constante (frames/s)
        # quel que soit le fps source -> comportement homogène 25/30/50 fps.
        if adaptive_fps:
            skip_with = max(1, round(fps / target_analyze_fps))
            skip_no = max(skip_with, 8)
        gap_frames = max(1, int(passage_gap_seconds * fps))
        base_name = "_".join(video_file.relative_to(input_path).with_suffix("").parts)
        tmp_path = _make_ocr_tmp_path()

        debug_dir = None
        video_debug = None
        if debug:
            debug_dir = output_path / "_DEBUG" / base_name
            debug_dir.mkdir(parents=True, exist_ok=True)
            video_debug = {"video": video_file.name, "fps": round(fps, 2), "passages": []}

        passages = []
        passage_state = {"current": [], "last_det": None, "idx": 0}

        def close_passage():
            cur = passage_state["current"]
            if not cur:
                return
            distinct = len({c["frame_index"] for c in cur})
            if distinct >= min_passage_distinct_frames:
                passage_state["idx"] += 1
                summ = _process_passage(cur, passage_state["idx"], fps, base_name,
                                        output_path, ocr, startlist, cfg, tmp_path, debug=debug)
                if summ is not None:
                    passages.append(summ)
                    if debug and video_debug is not None and "debug" in summ:
                        video_debug["passages"].append(summ["debug"])
                        # Ecriture incrementale : le JSON survit a un arret en cours de route.
                        if debug_dir is not None:
                            with open(debug_dir / "analyse.json", "w", encoding="utf-8") as f:
                                json.dump(video_debug, f, ensure_ascii=False, indent=2, default=str)
                    if summ.get("detected_number"):
                        emit("passage_done", video_name=video_file.name,
                             passage_index=summ["passage_index"], number=summ["detected_number"],
                             timecode=summ["timecode"], reliable=summ.get("reliable", False))
                    elif summ.get("illegible"):
                        emit("passage_done", video_name=video_file.name,
                             passage_index=summ["passage_index"], number="illisible",
                             timecode=summ["timecode"], reliable=False)
            passage_state["current"] = []

        frame_index = 0
        skip = skip_with
        try:
            while True:
                if stop_event is not None and stop_event.is_set():
                    summary["stopped"] = True
                    break
                ret, frame = cap.read()
                if not ret:
                    break
                frame_index += 1
                if frame_index % skip != 0:
                    continue

                results = model(frame, verbose=False, imgsz=yolo_imgsz, conf=yolo_conf,
                                **infer_kwargs)
                boxes = results[0].boxes.xyxy
                confs = results[0].boxes.conf

                if len(boxes) == 0:
                    skip = skip_no
                    if (multi_passage and passage_state["current"]
                            and passage_state["last_det"] is not None
                            and (frame_index - passage_state["last_det"]) > gap_frames):
                        close_passage()
                    continue

                skip = skip_with
                # Mode diagnostic : on sauvegarde la frame de base entiere UNE fois,
                # avec le numero de frame dans le nom (sert de reference aux crops).
                if debug and debug_dir is not None:
                    cv2.imwrite(str(debug_dir / f"f{frame_index:05d}_FULL.jpg"), frame)
                for box, conf in zip(boxes, confs):
                    yc = float(conf)
                    if yc < yolo_conf:
                        continue
                    x1, y1, x2, y2 = map(int, box[:4])
                    crop = frame[y1:y2, x1:x2].copy()
                    if crop.size == 0:
                        continue
                    cand = {
                        "frame_index": frame_index, "crop": crop,
                        "yolo_conf": yc, "area": (x2 - x1) * (y2 - y1),
                        "sharpness": laplacian_sharpness(crop), "bbox": [x1, y1, x2, y2],
                    }
                    if debug and debug_dir is not None:
                        # Sauvegarde de CHAQUE crop sorti par YOLO (mode diagnostic)
                        cid = f"f{frame_index:05d}_x{x1}y{y1}"
                        fname = f"{cid}_yolo{yc:.2f}.jpg"
                        cv2.imwrite(str(debug_dir / fname), crop)
                        cand["debug_id"] = cid
                        cand["debug_file"] = fname
                    passage_state["current"].append(cand)
                passage_state["last_det"] = frame_index

                if not multi_passage and len(passage_state["current"]) > 400:
                    passage_state["current"] = sorted(
                        passage_state["current"],
                        key=lambda c: (c["yolo_conf"], c["area"]), reverse=True,
                    )[:400]
        finally:
            close_passage()
            cap.release()
            if tmp_path.exists():
                tmp_path.unlink()

        # ── Fusion des passages (lisibles ET illisibles) ───────────────────
        # Un seul vehicule peut etre scinde en plusieurs morceaux (brieve perte de
        # detection), dont certains illisibles ("50"->illisible->"103"). Voir
        # _merge_passages() (extraite, testee dans test_passage_merge.py).
        fused = _merge_passages(passages, passage_gap_seconds)

        detected = [p for p in fused if p.get("detected_number")]
        illegible = [p for p in fused if p.get("illegible")]

        # Fusion par MEME numero, bornee dans le temps (voir _merge_distant_same_number) :
        # rattrape les occlusions plus longues que la fenetre de _merge_passages,
        # sans fusionner deux VRAIS passages distincts du meme numero.
        if len(detected) > 1:
            detected = _merge_distant_same_number(detected)

        # ── Ecriture des images : CROP uniquement (plus de _full) ──────────
        for p in detected:
            result = p["detected_number"]
            folder = output_path / (result if p.get("reliable") else os.path.join(DOUBT_FOLDER, result))
            folder.mkdir(parents=True, exist_ok=True)
            if p.get("crop_img") is not None:
                cv2.imwrite(str(folder / f"{p['file_stem']}.jpg"), p["crop_img"])
            # Frame ENTIÈRE (pour la review IA : évite les mauvais crops).
            save_full_frame(video_file, p.get("best_frame_index"),
                            folder / f"{p['file_stem']}_full.jpg")
            p["folder_path"] = str(folder)

        illeg_dir = None
        if illegible:
            # Crops illisibles regroupes dans un dossier au nom de la video (comme debug).
            illeg_dir = output_path / DOUBT_FOLDER / "_ILLISIBLE" / base_name
            illeg_dir.mkdir(parents=True, exist_ok=True)
            for p in illegible:
                if p.get("crop_img") is not None:
                    cv2.imwrite(str(illeg_dir / f"{p['file_stem']}.jpg"), p["crop_img"])
                save_full_frame(video_file, p.get("best_frame_index"),
                                illeg_dir / f"{p['file_stem']}_full.jpg")
                p["folder_path"] = str(illeg_dir)

        summary["passages_total"] += len(detected)

        # ── Sortie vidéo ──
        if detected and video_output:
            total_duration = frame_index / fps if fps else 0.0
            ext = video_file.suffix
            if len(detected) == 1:
                p = detected[0]
                dest_video = str(_dedupe_dest_path(Path(p["folder_path"]) / video_file.name))
                if move_video:
                    shutil.move(str(video_file), dest_video)
                else:
                    shutil.copy(str(video_file), dest_video)
                p["video_output"] = dest_video
            else:
                for p in detected:
                    start = max(0.0, p["start_sec"] - video_margin_seconds)
                    end = p["end_sec"] + video_margin_seconds
                    if total_duration:
                        end = min(end, total_duration)
                    duration = max(0.1, end - start)
                    clip_path = os.path.join(p["folder_path"], f"{p['file_stem']}{ext}")
                    if has_ffmpeg and extract_clip(str(video_file), start, duration, clip_path):
                        p["video_output"] = clip_path
                    else:
                        fallback = str(_dedupe_dest_path(Path(p["folder_path"]) / video_file.name))
                        shutil.copy(str(video_file), fallback)
                        p["video_output"] = fallback

        rec_status = None
        rec_passages = None
        if detected:
            summary["success"] += 1
            numbers = ", ".join(p["detected_number"] for p in detected)
            emit("video_done", index=index, total=len(video_files), video_name=video_file.name,
                 status="success", number=numbers, passages=len(detected),
                 elapsed=format_elapsed(perf_counter() - video_start))
            rec_status = "success"
            rec_passages = [{
                "number": p["detected_number"],
                "reliable": bool(p.get("reliable")),
                "timecode": p.get("timecode"),
                "start_sec": round(p.get("start_sec", 0.0), 2),
                "end_sec": round(p.get("end_sec", 0.0), 2),
                "folder": p.get("folder_path"),
                "clip": p.get("video_output"),
            } for p in detected]
        elif illegible and illeg_dir is not None:
            # Numéro illisible : la vidéo EST copiée, avec ses crops, dans le dossier
            # au nom de la vidéo (_A_VERIFIER/_ILLISIBLE/<nom_video>/).
            shutil.copy(str(video_file), str(illeg_dir / video_file.name))
            summary["no_ocr"] += 1
            emit("video_done", index=index, total=len(video_files), video_name=video_file.name,
                 status="illegible", number="illisible", passages=len(illegible),
                 elapsed=format_elapsed(perf_counter() - video_start))
            rec_status = "illegible"
            rec_passages = [{
                "number": None, "reliable": False,
                "timecode": p.get("timecode"),
                "start_sec": round(p.get("start_sec", 0.0), 2),
                "end_sec": round(p.get("end_sec", 0.0), 2),
                "folder": str(illeg_dir), "clip": None,
            } for p in illegible]
        else:
            shutil.copy(str(video_file), str(_dedupe_dest_path(no_result_dir / video_file.name)))
            summary["no_ocr"] += 1
            emit("video_done", index=index, total=len(video_files), video_name=video_file.name,
                 status="no_ocr", number=None, passages=0,
                 elapsed=format_elapsed(perf_counter() - video_start))
            rec_status = "no_ocr"
            rec_passages = []

        # Reprise : on ne memorise la video que si elle a ete traitee ENTIEREMENT
        # (un arret en plein milieu -> non enregistree -> refaite au prochain lancement).
        if rec_status is not None and not summary["stopped"]:
            record_video(rel, rec_status, rec_passages, perf_counter() - video_start)

        if debug and video_debug is not None and debug_dir is not None:
            with open(debug_dir / "analyse.json", "w", encoding="utf-8") as f:
                json.dump(video_debug, f, ensure_ascii=False, indent=2, default=str)
            emit("info", message=f"[debug] crops + analyse.json écrits dans {debug_dir}")

        if summary["stopped"]:
            emit("stopped", message="Arret demande par l'utilisateur")
            break

    # Recap CSV (numero -> video/timecode/dossier/clip), meme apres un arret.
    recap = write_recap_csv(output_path, done_map)
    if recap:
        summary["recap_csv"] = recap
        emit("info", message=f"Récap écrit : {RECAP_FILE}")

    summary["elapsed_seconds"] = round(perf_counter() - script_start, 3)
    emit("finished", summary=summary, elapsed=format_elapsed(summary["elapsed_seconds"]))
    return summary


# ── Pipeline PHOTOS ─────────────────────────────────────────────────────────────
# Une photo = UNE SEULE observation (pas de vote multi-frames possible). On
# reutilise directement _decide_passage en lui donnant les candidats YOLO
# trouves sur CETTE image (frame_index=0 pour tous). La fiabilite ne peut donc
# pas se baser sur "vu sur plusieurs frames" (min_distinct_frames) : elle
# repose sur la confiance de lecture, sauf si le numero figure sur la liste
# des engages (qui fait alors autorite).
PHOTO_RELIABLE_MIN_CONF = 0.80


def run_photo_pipeline(
    input_dir: str,
    output_dir: str,
    model_path: str,
    resume: bool = True,
    yolo_conf: float = 0.20,
    yolo_imgsz: int = 960,
    sharpness_min: float = 15.0,
    ocr_min_confidence: float = 0.20,
    top_k_candidates: int = 16,
    startlist_path: Optional[str] = None,
    startlist_strict: bool = False,
    move_photo: bool = False,
    ocr_choice: str = "mobile",
    early_accept: bool = False,
    fast_variants: bool = False,
    recognition_only: bool = False,
    debug: bool = False,
    on_event: Optional[Callable[[dict], None]] = None,
    stop_event: Optional[Event] = None,
) -> dict:
    input_path = Path(input_dir)
    output_path = Path(output_dir)
    model_file = Path(model_path)

    if not input_path.exists():
        raise FileNotFoundError(f"Dossier photos introuvable: {input_path}")
    if not model_file.exists():
        raise FileNotFoundError(f"Modele YOLO introuvable: {model_file}")
    output_path.mkdir(parents=True, exist_ok=True)

    # Reprise : memoire des photos deja traitees (survit a un arret/crash).
    # Meme fichier _PROGRESS.json que le mode video -> un dossier de sortie
    # peut melanger photos et videos sans se marcher dessus.
    done_map = load_progress(output_path) if resume else {}

    def record_photo(rel_key, status, passages_info, elapsed_s):
        done_map[rel_key] = {
            "status": status,
            "passages": passages_info,
            "elapsed_seconds": round(elapsed_s, 2),
        }
        save_progress(output_path, done_map)

    cfg = {
        "sharpness_min": sharpness_min,
        "min_distinct_frames": 1,  # sans effet ici (voir PHOTO_RELIABLE_MIN_CONF)
        "ocr_min_confidence": ocr_min_confidence,
        "top_k_candidates": top_k_candidates,
        "startlist_strict": startlist_strict,
        "early_accept": early_accept,
        "fast_variants": fast_variants,
        "recognition_only": recognition_only,
        "rec_predictor": None,
    }

    def emit(event_type: str, **payload) -> None:
        if on_event is not None:
            on_event({"type": event_type, **payload})

    script_start = perf_counter()
    model, infer_kwargs, ocr, yolo_imgsz_override = _load_yolo_and_ocr(
        model_file, ocr_choice, recognition_only, cfg, emit)
    if yolo_imgsz_override:
        yolo_imgsz = yolo_imgsz_override

    startlist = load_startlist(startlist_path)
    if startlist:
        emit("info", message=f"Liste d'engagés: {len(startlist)} numéros "
                             f"({'strict' if startlist_strict else 'bonus'})")

    output_resolved = output_path.resolve()
    input_resolved = input_path.resolve()
    if output_resolved in input_resolved.parents or output_resolved == input_resolved:
        emit("info", message=(
            "⚠️ Le dossier de sortie contient (ou est) le dossier d'entrée -> "
            "aucune photo ne peut être trouvée. Choisis un dossier de sortie "
            "SÉPARÉ, qui n'est ni parent ni ancêtre du dossier d'entrée."))

    photo_files = sorted(
        p for p in input_path.rglob("*")
        if p.is_file()
        and not p.name.startswith(".")
        and p.suffix.lower() in PHOTO_EXTENSIONS
        and output_resolved not in p.resolve().parents
    )
    emit("scan_done", total_videos=len(photo_files), input_dir=str(input_path))

    summary = {
        "total": len(photo_files), "success": 0, "no_ocr": 0, "errors": 0,
        "passages_total": 0, "stopped": False, "elapsed_seconds": 0.0,
    }
    no_result_dir = output_path / NO_RESULT_FOLDER
    no_result_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = _make_ocr_tmp_path()

    if resume and done_map:
        emit("info", message=f"Reprise : {len(done_map)} photo(s) déjà traitée(s) "
                             f"seront ignorée(s). (Décoche « Reprendre » pour tout refaire.)")

    for index, photo_file in enumerate(photo_files, start=1):
        if stop_event is not None and stop_event.is_set():
            summary["stopped"] = True
            emit("stopped", message="Arret demande par l'utilisateur")
            break

        rel = photo_file.relative_to(input_path).as_posix()
        if resume and rel in done_map:
            prev = done_map[rel]
            st = prev.get("status", "success")
            prev_pass = prev.get("passages") or []
            if st == "success":
                summary["success"] += 1
                summary["passages_total"] += len([p for p in prev_pass if p.get("number")])
            elif st in ("illegible", "no_ocr"):
                summary["no_ocr"] += 1
            elif st == "error":
                summary["errors"] += 1
            nums = ", ".join(p["number"] for p in prev_pass if p.get("number")) or None
            emit("video_done", index=index, total=len(photo_files), video_name=photo_file.name,
                 status=st, number=nums, passages=len(prev_pass),
                 elapsed="déjà fait", skipped=True)
            continue

        photo_start = perf_counter()
        emit("video_start", index=index, total=len(photo_files), video_name=photo_file.name)

        frame = cv2.imread(str(photo_file))
        if frame is None:
            summary["errors"] += 1
            emit("video_error", index=index, total=len(photo_files),
                 video_name=photo_file.name, error="Image illisible")
            continue

        try:
            results = model(frame, verbose=False, imgsz=yolo_imgsz, conf=yolo_conf, **infer_kwargs)
        except Exception as exc:
            summary["errors"] += 1
            emit("video_error", index=index, total=len(photo_files),
                 video_name=photo_file.name, error=str(exc))
            continue

        boxes = results[0].boxes.xyxy
        confs = results[0].boxes.conf
        candidates = []
        for box, conf in zip(boxes, confs):
            yc = float(conf)
            if yc < yolo_conf:
                continue
            x1, y1, x2, y2 = map(int, box[:4])
            crop = frame[y1:y2, x1:x2].copy()
            if crop.size == 0:
                continue
            candidates.append({
                "frame_index": 0, "crop": crop, "yolo_conf": yc,
                "area": (x2 - x1) * (y2 - y1), "sharpness": laplacian_sharpness(crop),
                "bbox": [x1, y1, x2, y2],
            })

        base_name = "_".join(photo_file.relative_to(input_path).with_suffix("").parts)
        rec_status, rec_passages = None, None

        if not candidates:
            shutil.copy(str(photo_file), str(_dedupe_dest_path(no_result_dir / photo_file.name)))
            summary["no_ocr"] += 1
            emit("video_done", index=index, total=len(photo_files), video_name=photo_file.name,
                 status="no_ocr", number=None, passages=0,
                 elapsed=format_elapsed(perf_counter() - photo_start))
            rec_status, rec_passages = "no_ocr", []
        else:
            winner, number_stats, ocr_log, ranked = _decide_passage(
                candidates, ocr, startlist, cfg, tmp_path, debug=debug)
            if winner is not None and not (is_valid_number(winner["text"]) or winner["in_startlist"]):
                winner = None

            if winner is None:
                # YOLO a vu quelque chose mais l'OCR est illisible. Un sous-dossier
                # par photo (comme en mode video par nom de video) : gather_crops()
                # de review_ai attend une STRUCTURE EN SOUS-DOSSIERS sous _ILLISIBLE.
                best = max(candidates, key=lambda c: c["sharpness"] * c["yolo_conf"], default=None)
                illeg_dir = output_path / DOUBT_FOLDER / "_ILLISIBLE" / base_name
                illeg_dir.mkdir(parents=True, exist_ok=True)
                if best is not None:
                    cv2.imwrite(str(illeg_dir / f"{base_name}_crop.jpg"), best["crop"])
                shutil.copy(str(photo_file), str(illeg_dir / photo_file.name))
                summary["no_ocr"] += 1
                emit("video_done", index=index, total=len(photo_files), video_name=photo_file.name,
                     status="illegible", number="illisible", passages=1,
                     elapsed=format_elapsed(perf_counter() - photo_start))
                rec_status = "illegible"
                rec_passages = [{"number": None, "reliable": False, "timecode": None,
                                 "folder": str(illeg_dir), "clip": None}]
            else:
                stat = number_stats[winner["text"]]
                result = winner["text"]
                # Fiabilite : pas de vote multi-frames sur une photo unique -> on se
                # base sur la confiance de lecture (deja filtree par ocr_min_confidence)
                # ou sur la liste des engages, qui fait toujours autorite.
                reliable = winner["in_startlist"] or winner["avg_conf"] >= PHOTO_RELIABLE_MIN_CONF
                folder = output_path / (result if reliable else os.path.join(DOUBT_FOLDER, result))
                folder.mkdir(parents=True, exist_ok=True)
                if stat.get("crop") is not None:
                    cv2.imwrite(str(folder / f"{base_name}_crop.jpg"), stat["crop"])
                dest = _dedupe_dest_path(folder / photo_file.name)
                if move_photo:
                    shutil.move(str(photo_file), str(dest))
                else:
                    shutil.copy(str(photo_file), str(dest))
                summary["success"] += 1
                summary["passages_total"] += 1
                emit("video_done", index=index, total=len(photo_files), video_name=photo_file.name,
                     status="success", number=result, passages=1,
                     elapsed=format_elapsed(perf_counter() - photo_start))
                rec_status = "success"
                rec_passages = [{"number": result, "reliable": reliable, "timecode": None,
                                 "folder": str(folder), "clip": str(dest)}]

        if rec_status is not None and not summary["stopped"]:
            record_photo(rel, rec_status, rec_passages, perf_counter() - photo_start)

        if summary["stopped"]:
            break

    if tmp_path.exists():
        tmp_path.unlink()

    recap = write_recap_csv(output_path, done_map)
    if recap:
        summary["recap_csv"] = recap
        emit("info", message=f"Récap écrit : {RECAP_FILE}")

    summary["elapsed_seconds"] = round(perf_counter() - script_start, 3)
    emit("finished", summary=summary, elapsed=format_elapsed(summary["elapsed_seconds"]))
    return summary
