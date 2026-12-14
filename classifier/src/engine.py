import os
os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"

import csv
import json
import shutil
import tempfile
import subprocess
from datetime import datetime
from pathlib import Path
from time import perf_counter
from threading import Event
from typing import Callable, Optional

import cv2
from paddleocr import PaddleOCR
from ultralytics import YOLO

import perf
import sort_workers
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
        log.warning("Detection du GPU impossible - repli sur CPU", exc_info=True)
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


from rallye_common import (VIDEO_EXTENSIONS, PHOTO_EXTENSIONS,
                           normalize_number as normalize_text, is_valid_number,
                           load_startlist, dedupe_dest_path, media_in)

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
# Elargissement horizontal avant lecture : les chiffres etroits des plaques sont
# mal lus par PP-OCR (7 et 11 lus "1", avec assurance). Mesure sur 195 videos :
# 186 justes / 1 fausse, contre 180 / 7 sans. 2.2 est trop (370 lu "70").
OCR_STRETCH_X = 1.6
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
# Fragment "faible" : un numero lu sur une seule frame. Seul ce genre de
# fragment peut etre absorbe par un passage FIABLE voisin portant un autre
# numero (lecture parasite de la meme voiture). Au-dela, deux numeros
# differents restent deux voitures : mieux vaut un passage en trop dans
# _A_VERIFIER qu'une voiture perdue.
PASSAGE_WEAK_FRAGMENT_FRAMES = 1
# Scission d'un passage (voitures qui se suivent sans trou de detection) :
# un second numero n'est detache que s'il est lu sur au moins N frames, sur
# une plage de temps DISJOINTE de celle du numero gagnant (un sponsor, lui,
# est lu en meme temps que le vrai numero -> plages qui se chevauchent).
PASSAGE_SPLIT_MIN_FRAMES = 3
# Video avec UN seul passage : copiee entiere, sauf si elle contient beaucoup
# d'images hors passage (camera fixe de 2 h avec une voiture) -> on decoupe
# alors un clip, comme pour plusieurs passages.
SINGLE_PASSAGE_WHOLE_VIDEO_SLACK_SEC = 120.0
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
    crop = cv2.resize(crop, None, fx=OCR_STRETCH_X, fy=1.0, interpolation=cv2.INTER_CUBIC)
    h, w = crop.shape[:2]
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
        except (KeyError, IndexError, TypeError):
            pass  # champ absent sous ce nom : on essaie le suivant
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


def _ocr_variant(ocr, cfg, tmp_path, variant_image):
    """Ecrit une variante d'image dans tmp_path et la fait lire par l'OCR.
    Renvoie [(texte_brut, score)] (vide si l'image ne s'encode pas)."""
    perf.count("appels_ocr")
    with perf.stage("ocr_ecriture"):
        ok, buffer = cv2.imencode(".jpg", variant_image)
        if not ok:
            return []
        with open(tmp_path, "wb") as f:
            f.write(buffer.tobytes())
    with perf.stage("ocr"):
        return _run_ocr(ocr, cfg, tmp_path)


def _ocr_variants(crop, cfg):
    perf.count("crops_ocr")
    with perf.stage("ocr_pretraitement"):
        return build_ocr_variants(crop, fast=cfg.get("fast_variants", False))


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


def _transfer(src: Path, dest: Path, move: bool) -> Path:
    """Copie (ou deplace si `move`) src vers dest, sans jamais ecraser un
    fichier existant. Renvoie le chemin reellement ecrit."""
    dest = dedupe_dest_path(dest)
    with perf.stage("copie_fichiers"):
        if move:
            shutil.move(str(src), str(dest))
        else:
            shutil.copy(str(src), str(dest))
    return dest


def extract_clip(src_path: str, start_sec: float, duration_sec: float, out_path: str) -> bool:
    """Découpe un clip via ffmpeg (copie de flux rapide, ré-encodage en secours)."""
    with perf.stage("ffmpeg_decoupe"):
        perf.count("clips_decoupes")
        return _extract_clip(src_path, start_sec, duration_sec, out_path)


def _extract_clip(src_path, start_sec, duration_sec, out_path) -> bool:
    fast = [
        FFMPEG, "-y", "-ss", f"{start_sec:.3f}", "-i", src_path,
        "-t", f"{duration_sec:.3f}", "-c", "copy",
        "-avoid_negative_ts", "make_zero", out_path,
    ]
    if subprocess.run(fast, capture_output=True).returncode == 0 and os.path.exists(out_path):
        return True
    perf.count("clips_reencodes")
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
    if len(pooled) > limit:
        step = len(pooled) / limit
        pooled = [pooled[min(int(i * step), len(pooled) - 1)] for i in range(limit)]
    if cfg.get("early_accept"):
        # L'arret anticipe coupe la lecture apres quelques crops : dans l'ordre
        # chronologique, il ne verrait que le DEBUT du passage (et raterait une
        # 2e voiture collee a la 1re). Ordre "grossier -> fin" : tout prefixe
        # de la liste couvre deja toute la duree du passage.
        pooled = [pooled[i] for i in _coarse_to_fine_order(len(pooled))]
    return pooled


def _coarse_to_fine_order(n):
    """Indices 0..n-1 : bornes, milieu, quarts, huitiemes... (sans doublon)."""
    if n <= 2:
        return list(range(n))
    order, seen = [], set()
    queue = [(0, n - 1)]
    for i in (0, n - 1):
        order.append(i)
        seen.add(i)
    while queue:
        lo, hi = queue.pop(0)
        mid = (lo + hi) // 2
        if mid not in seen:
            order.append(mid)
            seen.add(mid)
        if mid - lo > 1:
            queue.append((lo, mid))
        if hi - mid > 1:
            queue.append((mid, hi))
    order.extend(i for i in range(n) if i not in seen)
    return order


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
        for variant_name, variant_image in _ocr_variants(candidate["crop"], cfg):
            for raw_text, score in _ocr_variant(ocr, cfg, tmp_path, variant_image):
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
    with perf.stage("image_complete"):
        return _save_full_frame(video_path, frame_index, out_path)


def _save_full_frame(video_path, frame_index, out_path) -> bool:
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


# ── Suivi de la voiture (meme voiture ou voiture suivante ?) ──────────────────
# Deux lectures differentes d'un meme passage (soleil sur le pare-brise, reflet,
# numero en partie cache, flou...) ressemblent a deux voitures qui se suivent :
# deux numeros, a des moments differents. Ce qui les distingue, c'est la
# TRAJECTOIRE de la zone detectee : une meme voiture se deplace de facon
# continue (position previsible, taille qui evolue doucement), alors qu'une
# voiture suivante fait "sauter" la zone (elle reapparait a l'entree du champ,
# plus petite, loin d'ou la precedente devait etre).
TRACK_FIRST_STEP_DIAG = 2.5   # 1er pas (vitesse inconnue) : ecart max, en diagonales de zone
TRACK_MAX_ERROR_DIAG = 1.2    # ecart max a la position predite par la vitesse
TRACK_MAX_SIZE_RATIO = 1.8    # variation de surface max entre deux images suivies


def _box_geom(bbox):
    x1, y1, x2, y2 = bbox
    w, h = max(1, x2 - x1), max(1, y2 - y1)
    return (x1 + x2) / 2, (y1 + y2) / 2, (w * w + h * h) ** 0.5, w * h


def _build_track(candidates):
    """Suit la zone du numero image par image : [(frame_index, bbox)].
    A chaque image, garde la zone la plus proche (position ET taille) de la
    precedente, pour ne pas sauter sur un sponsor detecte a cote."""
    by_frame = {}
    for c in candidates:
        if c.get("bbox"):
            by_frame.setdefault(c["frame_index"], []).append(c)
    track = []
    for frame in sorted(by_frame):
        boxes = by_frame[frame]
        if not track:
            best = max(boxes, key=lambda c: (c["yolo_conf"], c["area"]))
        else:
            px, py, pdiag, parea = _box_geom(track[-1][1])

            def cost(c):
                cx, cy, _d, area = _box_geom(c["bbox"])
                dist = ((cx - px) ** 2 + (cy - py) ** 2) ** 0.5 / pdiag
                return dist + abs(area / parea - 1)
            best = min(boxes, key=cost)
        track.append((frame, list(best["bbox"])))
    return track


def _track_step_ok(before, prev, cur):
    """La zone `cur` est-elle la suite de `prev` (meme voiture) ? `before`
    (point precedent, ou None) sert a estimer la vitesse."""
    (f1, b1), (f2, b2) = prev, cur
    x1, y1, d1, a1 = _box_geom(b1)
    x2, y2, d2, a2 = _box_geom(b2)
    if max(a1, a2) / min(a1, a2) > TRACK_MAX_SIZE_RATIO:
        return False
    if before is not None and f1 > before[0]:
        x0, y0, _d0, _a0 = _box_geom(before[1])
        vx, vy = (x1 - x0) / (f1 - before[0]), (y1 - y0) / (f1 - before[0])
        px, py, tol = x1 + vx * (f2 - f1), y1 + vy * (f2 - f1), TRACK_MAX_ERROR_DIAG
    else:
        px, py, tol = x1, y1, TRACK_FIRST_STEP_DIAG
    return ((x2 - px) ** 2 + (y2 - py) ** 2) ** 0.5 / max(d1, d2) <= tol


def _track_continuous(track, frame_from, frame_to):
    """Vrai si la zone suivie avance sans saut de frame_from a frame_to.
    Faux s'il n'y a pas de quoi juger (pas de zones) : on reste prudent."""
    idx = [i for i, (f, _b) in enumerate(track) if frame_from <= f <= frame_to]
    if len(idx) < 2:
        return False
    for i in range(idx[0] + 1, idx[-1] + 1):
        before = track[i - 2] if i >= 2 else None
        if not _track_step_ok(before, track[i - 1], track[i]):
            return False
    return True


def _tracks_join(track_a, track_b):
    """Vrai si track_b (plus tard) prolonge track_a sans saut : meme voiture
    perdue un instant par la detection (eblouissement, obstacle...)."""
    if not track_a or not track_b:
        return False
    before = track_a[-2] if len(track_a) >= 2 else None
    return _track_step_ok(before, track_a[-1], track_b[0])


def _group_same_car(numbers, track, score_of):
    """Regroupe les numeros consecutifs (issus de _split_numbers) entre
    lesquels la voiture suivie n'a fait AUCUN saut : c'est la meme voiture,
    lue differemment. Chaque groupe garde le numero au meilleur score.

    Renvoie [(numero, (frame_min, frame_max), [numeros_ecartes])]."""
    groups = [[numbers[0]]]
    for prev, cur in zip(numbers, numbers[1:]):
        if _track_continuous(track, prev[1][1], cur[1][0]):
            groups[-1].append(cur)
        else:
            groups.append([cur])
    out = []
    for g in groups:
        best = max(g, key=lambda n: score_of(n[0]))[0]
        span = (min(n[1][0] for n in g), max(n[1][1] for n in g))
        out.append((best, span, [n[0] for n in g if n[0] != best]))
    return out


def _split_numbers(winner, ranked, number_stats, min_frames=PASSAGE_SPLIT_MIN_FRAMES):
    """Numeros d'un meme passage qui correspondent a des voitures DIFFERENTES.

    Un passage = une suite de detections sans trou > "ecart entre passages".
    Deux voitures qui se suivent de pres tombent donc dans le meme passage, et
    le vote n'en garderait qu'une. Ici, un numero concurrent est detache s'il
    est bien lu (format valide ou liste des engages, >= min_frames frames) et
    que TOUTES ses lectures sont sur une plage de temps disjointe de celles
    des numeros deja retenus. Un sponsor ou une lecture parasite de la meme
    voiture est lu en meme temps que le vrai numero -> plages qui se
    chevauchent -> pas de scission.

    Renvoie [(numero, (frame_min, frame_max))] tries dans le temps ; toujours
    au moins le gagnant."""
    def span(number):
        frames = number_stats[number]["frames"]
        return min(frames), max(frames)

    kept = [(winner["text"], span(winner["text"]))]
    for entry in ranked:
        number = entry["text"]
        if number == winner["text"] or entry["distinct_frames"] < min_frames:
            continue
        if not (is_valid_number(number) or entry["in_startlist"]):
            continue
        lo, hi = span(number)
        if all(hi < k_lo or lo > k_hi for _n, (k_lo, k_hi) in kept):
            kept.append((number, (lo, hi)))
    return sorted(kept, key=lambda k: k[1][0])


def _process_passage(passage_candidates, fps, ocr, startlist, cfg, tmp_path, debug=False):
    """Decide le(s) numero(s) d'un passage. Renvoie une LISTE de resumes
    (plusieurs si le passage contient des voitures qui se suivent, voir
    _split_numbers) ; l'appelant attribue passage_index et file_stem."""
    if not passage_candidates:
        return []

    def time_fields(cands):
        start_sec = min(c["frame_index"] for c in cands) / fps if fps else 0.0
        end_sec = max(c["frame_index"] for c in cands) / fps if fps else 0.0
        return {"start_sec": round(start_sec, 3), "end_sec": round(end_sec, 3),
                "timecode": format_timecode(start_sec), "detected_number": None}

    winner, number_stats, ocr_log, ranked = _decide_passage(
        passage_candidates, ocr, startlist, cfg, tmp_path, debug=debug)

    summary = time_fields(passage_candidates)

    if debug:
        summary["debug"] = {
            "timecode": summary["timecode"],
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
    # "L"...), on ne cree pas de dossier bidon : on prend le meilleur candidat
    # VALIDE derriere lui (le bruit ne doit pas masquer une vraie lecture), et
    # s'il n'y en a aucun le passage est illisible. La liste de depart fait
    # autorite sur le format.
    winner = next((e for e in ranked if is_valid_number(e["text"]) or e["in_startlist"]), None)

    if winner is None:
        # YOLO a vu quelque chose mais l'OCR est illisible. On N'ECRIT RIEN ici :
        # la decision (absorber dans un passage voisin, ou creer une entree
        # _ILLISIBLE) se prend APRES fusion, dans _store_video.
        best = max(passage_candidates, key=lambda c: c["sharpness"] * c["yolo_conf"])
        summary["illegible"] = True
        summary["crop_img"] = best["crop"]
        summary["best_frame_index"] = best["frame_index"]
        return [summary]

    entries = {e["text"]: e for e in ranked}

    def number_fields(number, cands, absorbed=()):
        entry, stat = entries[number], number_stats[number]
        reliable = (entry["distinct_frames"] >= cfg["min_distinct_frames"]) or entry["in_startlist"]
        # Pas d'ecriture ici : on garde le crop, le dossier est cree apres fusion.
        return {
            "detected_number": number,
            "reliable": reliable,
            "distinct_frames": entry["distinct_frames"],
            "avg_conf": entry["avg_conf"],
            "in_startlist": entry["in_startlist"],
            "final_score": entry["final_score"],
            "crop_img": stat["crop"],
            "best_frame_index": stat.get("crop_frame_index"),
            # Trajectoire de la zone : sert a recoller, apres coup, un passage
            # coupe en deux par une perte de detection (voir _merge_target).
            "track": _build_track(cands),
            "absorbed": list(absorbed),
        }

    numbers = (_split_numbers(winner, ranked, number_stats)
               if cfg.get("split_passages") and len(ranked) > 1 else [(winner["text"], None)])
    groups = [(winner["text"], None, [])]
    if len(numbers) > 1:
        # Un numero lu a un autre moment n'est une AUTRE voiture que si la zone
        # suivie a "saute" entre les deux ; sinon c'est une mauvaise lecture de
        # la meme voiture (soleil, reflet...) -> on garde la meilleure.
        groups = _group_same_car(numbers, _build_track(passage_candidates),
                                 lambda n: entries[n]["final_score"])
    if len(groups) == 1:
        number, _span, absorbed = groups[0]
        summary.update(number_fields(number, passage_candidates, absorbed))
        return [summary]

    # Plusieurs voitures : on coupe entre les plages de lecture de deux
    # voitures consecutives, et chaque morceau garde ses propres candidats.
    cuts = [(a_hi + b_lo) / 2 for (_a, (_alo, a_hi), _x), (_b, (b_lo, _bhi), _y)
            in zip(groups, groups[1:])]
    summaries = []
    for i, (number, _span, absorbed) in enumerate(groups):
        lo = cuts[i - 1] if i > 0 else float("-inf")
        hi = cuts[i] if i < len(cuts) else float("inf")
        part = [c for c in passage_candidates if lo < c["frame_index"] <= hi]
        sub = time_fields(part)
        sub.update(number_fields(number, part, absorbed))
        summaries.append(sub)
    if debug:
        summaries[0]["debug"] = summary["debug"]
    return summaries


# ── Reprise (checkpoint) & recap CSV ───────────────────────────────────────────
PROGRESS_FILE = "_PROGRESS.json"
RECAP_FILE = "_RECAP.csv"
# Temps par etape + compteurs + resultat brut du moteur, par media (lu par
# bench.py pour comparer deux versions sur le meme jeu de test).
MEASURES_FILE = "_MESURES.json"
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


def load_measures(output_dir) -> dict:
    p = Path(output_dir) / MEASURES_FILE
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            log.exception("Mesures illisibles (%s) - repartent de zero", p)
    return {}


def save_measures(output_dir, measures) -> None:
    p = Path(output_dir) / MEASURES_FILE
    try:
        p.write_text(json.dumps(measures, ensure_ascii=False, indent=1, default=str),
                     encoding="utf-8")
    except Exception:
        log.exception("Echec ecriture des mesures (%s)", p)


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
        log.exception("Echec ecriture du recap %s", recap)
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

    # Videos ET photos (sans les crops/frames generes par le moteur).
    media_files = media_in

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
        log.exception("Echec export du recap %s", recap)
        return None


# ── Chargement YOLO + OCR (partagé vidéo/photo) ────────────────────────────────
def _load_yolo_and_ocr(model_file, ocr_choice, recognition_only, cfg, emit):
    """Charge le modele YOLO (+ device/acceleration) et l'OCR PaddleOCR.
    Renvoie (model, infer_kwargs, ocr, yolo_imgsz_override).
    yolo_imgsz_override n'est pas None que si un modele EXPORTE (imgsz fige) est utilise.
    """
    emit("info", message="Chargement YOLO...")
    with perf.stage("chargement_yolo"):
        loaded = _load_yolo(model_file, cfg, emit)
    emit("info", message="Chargement OCR...")
    with perf.stage("chargement_ocr"):
        ocr = _load_ocr(ocr_choice, recognition_only, cfg, emit)
    model, infer_kwargs, yolo_imgsz_override = loaded
    return model, infer_kwargs, ocr, yolo_imgsz_override


def _load_yolo(model_file, cfg, emit):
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
        emit("info", message=f"Modèle accéléré : {exported.name} "
                             f"(imgsz {yolo_imgsz_override}) — précision identique, beaucoup plus rapide")
    else:
        model = YOLO(str(model_file))
        emit("info", message=f"YOLO tourne sur : {_device_label(yolo_device)}"
                             + (" (FP16)" if yolo_half else ""))
    if (not use_exported) and yolo_device == "cpu":
        emit("info", message="Attention, CPU détecté : la haute résolution sera lente. "
                             "GPU NVIDIA + torch CUDA = 10-50x plus rapide (voir doc).")
    # kwargs d'inference YOLO : on ne passe 'device'/'half' que s'ils servent
    # (half est deprecie cote ultralytics et logge un warning a chaque appel
    # meme a False -> on l'omet sauf sur GPU NVIDIA ou il apporte vraiment ~2x).
    infer_kwargs = {}
    if yolo_device is not None:
        infer_kwargs["device"] = yolo_device
    if yolo_half:
        infer_kwargs["half"] = True
    cfg["_modele_yolo"] = (exported.name if use_exported else model_file.name)
    cfg["_device_yolo"] = ("export" if use_exported else _device_label(yolo_device))
    return model, infer_kwargs, yolo_imgsz_override


def _onnx_available() -> bool:
    try:
        import onnxruntime  # noqa: F401  (absent sur Mac Intel et vieux macOS)
        return True
    except Exception:
        return False


def _load_ocr(ocr_choice, recognition_only, cfg, emit):
    """Memes modeles dans les deux cas : ONNX Runtime les execute environ 4 fois
    plus vite (textes identiques) ; Paddle reste le repli si ONNX ne peut pas
    demarrer (paquet absent, telechargement du modele impossible...).
    RALLYE_OCR_ENGINE=paddle force l'ancien moteur."""
    # Choix de l'OCR. "mobile" (defaut) = rapide ; "server" = plus precis mais
    # ~3-4x plus lent sur CPU. (Le Vision LLM sera branche ici plus tard.)
    if ocr_choice == "server":
        det_name, rec_name = "PP-OCRv5_server_det", "PP-OCRv5_server_rec"
    else:
        det_name, rec_name = "PP-OCRv5_mobile_det", "PP-OCRv5_mobile_rec"
    emit("info", message=f"OCR : {ocr_choice}")
    if os.environ.get("RALLYE_OCR_ENGINE", "").strip().lower() != "paddle" and _onnx_available():
        try:
            ocr, rec = _build_ocr(det_name, rec_name, recognition_only, engine="onnxruntime")
            cfg["_moteur_ocr"] = "onnxruntime"
            if rec is not None:
                cfg["rec_predictor"] = rec
                emit("info", message="Reconnaissance seule activée (OCR plus rapide).")
            return ocr
        except Exception as exc:
            log.warning("OCR ONNX impossible - repli sur Paddle", exc_info=True)
            emit("info", message=f"OCR ONNX indisponible ({exc}) — OCR Paddle utilisé (plus lent).")
    cfg["_moteur_ocr"] = "paddle"
    ocr, _ = _build_ocr(det_name, rec_name, False)
    # Reconnaissance seule (option vitesse) : on saute l'etage de detection.
    if recognition_only:
        try:
            from paddleocr import TextRecognition
            cfg["rec_predictor"] = TextRecognition(model_name=rec_name)
            emit("info", message="Reconnaissance seule activée (OCR plus rapide).")
        except Exception as exc:
            emit("info", message=f"Reconnaissance seule indisponible ({exc}) — OCR complet utilisé.")
            cfg["recognition_only"] = False
    return ocr


def _build_ocr(det_name, rec_name, recognition_only, **backend):
    """(OCR complet, reconnaissance seule ou None) sur le moteur demande."""
    ocr = PaddleOCR(
        text_detection_model_name=det_name,
        text_recognition_model_name=rec_name,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        **backend,
    )
    rec = None
    if recognition_only:
        from paddleocr import TextRecognition
        rec = TextRecognition(model_name=rec_name, **backend)
    return ocr, rec


def _merge_target(prev, p):
    """Si prev et p (proches dans le temps) sont la MEME voiture, renvoie le
    fragment a garder ; sinon None.

    - au moins un illisible : fragment de la voiture lisible voisine ;
    - meme numero : meme voiture coupee par une occlusion ;
    - numeros differents mais la zone suivie continue sans saut d'un fragment
      a l'autre : meme voiture perdue un instant (eblouissement) et relue
      differemment -> on garde la meilleure lecture ;
    - sinon deux voitures, SAUF si l'un est un fragment faible (lu sur une
      seule frame, non fiable) a cote d'un passage fiable -> lecture parasite,
      absorbee par le fiable."""
    a, b = prev.get("detected_number"), p.get("detected_number")
    if not a or not b or a == b:
        rank = lambda x: (bool(x.get("detected_number")), bool(x.get("reliable")),
                          x.get("distinct_frames", 0))
        return prev if rank(prev) >= rank(p) else p
    if _tracks_join(prev.get("track"), p.get("track")):
        return prev if prev.get("final_score", 0) >= p.get("final_score", 0) else p

    def weak(x):
        return (not x.get("reliable")
                and x.get("distinct_frames", 0) <= PASSAGE_WEAK_FRAGMENT_FRAMES)
    if prev.get("reliable") and weak(p):
        return prev
    if p.get("reliable") and weak(prev):
        return p
    return None


def _merge_passages(passages, passage_gap_seconds):
    """Fusionne les passages adjacents dans le temps qui sont probablement le
    meme vehicule scinde (breve perte de detection) - voir _merge_target pour
    les regles. Deux numeros differents bien lus restent toujours deux
    voitures distinctes, qu'ils soient fiables ou non.

    Le fragment garde conserve SON numero et SA fiabilite : un fragment
    absorbe ne peut ni changer le numero, ni rendre "fiable" un numero
    douteux (seules les frames d'un MEME numero s'additionnent).

    Extrait de run_basic_pipeline pour etre testable isolement (pas d'IO,
    pas de dependance a cv2/YOLO/OCR - juste des dicts) ; voir test_passage_merge.py."""
    all_passages = sorted(passages, key=lambda p: p["start_sec"])
    merge_window = max(passage_gap_seconds * PASSAGE_MERGE_GAP_MULTIPLIER,
                       PASSAGE_MERGE_MIN_WINDOW_SEC)
    fused = []
    for p in all_passages:
        prev = fused[-1] if fused else None
        keep = None
        if prev is not None and p["start_sec"] - prev["end_sec"] <= merge_window:
            keep = _merge_target(prev, p)
        if keep is None:
            fused.append(p)
            continue
        other = p if keep is prev else prev
        same_number = (keep.get("detected_number")
                       and keep.get("detected_number") == other.get("detected_number"))
        if other.get("detected_number") and not same_number:
            keep["absorbed"] = (keep.get("absorbed", []) + [other["detected_number"]]
                                + other.get("absorbed", []))
        if keep.get("track") or other.get("track"):
            # Trajectoire prolongee : permet d'enchainer plusieurs coupures.
            keep["track"] = sorted((keep.get("track") or []) + (other.get("track") or []))
        if same_number:
            keep["distinct_frames"] = keep.get("distinct_frames", 0) + other.get("distinct_frames", 0)
            keep["reliable"] = bool(keep.get("reliable") or other.get("reliable"))
        keep["start_sec"] = min(prev["start_sec"], p["start_sec"])
        keep["end_sec"] = max(prev["end_sec"], p["end_sec"])
        fused[-1] = keep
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


# ── Socle commun aux pipelines vidéo et photo ─────────────────────────────────
class _Run:
    """Etat d'un traitement : evenements vers l'UI, reprise (_PROGRESS.json),
    compteurs du resume et recap final. Commun aux modes video et photo."""

    def __init__(self, input_dir, output_dir, model_path, resume, on_event, label):
        self.input_path = Path(input_dir)
        self.output_path = Path(output_dir)
        self.model_file = Path(model_path)
        self.label = label  # "vidéo" / "photo", pour les messages
        if not self.input_path.exists():
            raise FileNotFoundError(f"Dossier {label}s introuvable: {self.input_path}")
        if not self.model_file.exists():
            raise FileNotFoundError(f"Modele YOLO introuvable: {self.model_file}")
        self.output_path.mkdir(parents=True, exist_ok=True)
        self.no_result_dir = self.output_path / NO_RESULT_FOLDER
        self.no_result_dir.mkdir(parents=True, exist_ok=True)
        self.resume = resume
        # Memoire des medias deja traites (survit a un arret/crash). Meme fichier
        # pour photos et videos : un dossier de sortie peut melanger les deux.
        self.done_map = load_progress(self.output_path) if resume else {}
        self.on_event = on_event
        self.started = perf_counter()
        # Mesures (voir perf.py) : chargement des modeles, puis un Recorder par
        # media. Fusionnees avec celles d'une session precedente a la reprise.
        self.measures = load_measures(self.output_path) if resume else {}
        self.measures.setdefault("format", 1)
        self.measures.setdefault("medias", {})
        self.measures.setdefault("sessions", [])
        self.session = {"debut": datetime.now().isoformat(timespec="seconds"),
                        "environnement": perf.environment_info()}
        self.measures["sessions"].append(self.session)
        self.load_perf = perf.Recorder()
        self.media_perf = None
        self.session_perf = perf.Recorder()  # cumul des medias de cette session
        self.summary = {
            # success = medias ranges sous au moins un numero, dont `doubt` ont
            # encore un numero douteux (_A_VERIFIER) ; no_ocr = illisibles +
            # sans resultat.
            "total": 0, "success": 0, "doubt": 0, "no_ocr": 0, "errors": 0,
            "passages_total": 0,
            # Medias reellement analyses (hors reprise) : base de l'estimation de temps.
            "processed": 0,
            "stopped": False, "elapsed_seconds": 0.0,
        }

    def emit(self, event_type: str, **payload) -> None:
        if self.on_event is not None:
            self.on_event({"type": event_type, **payload})

    def load_models(self, cfg, ocr_choice, recognition_only, startlist_path,
                    startlist_strict, yolo_imgsz):
        """Charge YOLO + OCR + liste des engages. Renvoie
        (model, infer_kwargs, ocr, yolo_imgsz_effectif, startlist)."""
        with perf.recording(self.load_perf):
            model, infer_kwargs, ocr, imgsz_override = _load_yolo_and_ocr(
                self.model_file, ocr_choice, recognition_only, cfg, self.emit)
        self.session["modele_yolo"] = cfg.get("_modele_yolo")
        self.session["execution_yolo"] = cfg.get("_device_yolo")
        self.session["moteur_ocr"] = cfg.get("_moteur_ocr")
        self.session["chargement"] = self.load_perf.to_dict()
        startlist = load_startlist(startlist_path)
        if startlist:
            self.emit("info", message=f"Liste d'engagés: {len(startlist)} numéros "
                                      f"({'strict' if startlist_strict else 'bonus'})")
        return model, infer_kwargs, ocr, imgsz_override or yolo_imgsz, startlist

    def on_worker_events(self, events):
        """Messages d'une analyse faite dans un processus fils."""
        for event in events:
            if self.on_event is not None:
                self.on_event(event)

    def list_media(self, extensions) -> list:
        """Scan RECURSIF de l'entree, en excluant le dossier de sortie (sinon,
        s'il est imbrique dans l'entree, on retraiterait les fichiers produits)."""
        output_resolved = self.output_path.resolve()
        input_resolved = self.input_path.resolve()
        # Sortie = ancetre de l'entree : l'exclusion filtrerait TOUT sans le dire.
        if output_resolved in input_resolved.parents or output_resolved == input_resolved:
            self.emit("info", message=(
                f"Attention : le dossier de sortie contient (ou est) le dossier d'entrée -> "
                f"aucune {self.label} ne peut être trouvée. Choisis un dossier de sortie "
                f"SÉPARÉ, qui n'est ni parent ni ancêtre du dossier d'entrée."))
        files = sorted(
            p for p in self.input_path.rglob("*")
            if p.is_file()
            and not p.name.startswith(".")          # exclut ._AppleDouble (macOS) et fichiers caches
            and p.suffix.lower() in extensions
            and output_resolved not in p.resolve().parents
        )
        self.summary["total"] = len(files)
        self.emit("scan_done", total_videos=len(files), input_dir=str(self.input_path))
        if self.resume and self.done_map:
            self.emit("info", message=f"Reprise : {len(self.done_map)} {self.label}(s) déjà "
                                      f"traitée(s) seront ignorée(s). (Décoche « Reprendre » "
                                      f"pour tout refaire.)")
        return files

    def rel(self, media_file: Path) -> str:
        return media_file.relative_to(self.input_path).as_posix()

    def base_name(self, media_file: Path) -> str:
        """Nom unique du media dans la sortie (sous-dossiers d'entree inclus)."""
        return "_".join(media_file.relative_to(self.input_path).with_suffix("").parts)

    def stop_requested(self, stop_event) -> bool:
        if stop_event is not None and stop_event.is_set():
            self.summary["stopped"] = True
            self.emit("stopped", message="Arret demande par l'utilisateur")
            return True
        return False

    @staticmethod
    def _has_doubt(status, passages_info) -> bool:
        """Media classe mais avec au moins un numero douteux ou une voiture
        illisible -> il reste quelque chose a verifier a la main."""
        return status == "success" and any(
            not p.get("number") or not p.get("reliable") for p in passages_info)

    def _count(self, status, passages_info):
        s = self.summary
        if status == "success":
            s["success"] += 1
            s["passages_total"] += sum(1 for p in passages_info if p.get("number"))
            if self._has_doubt(status, passages_info):
                s["doubt"] += 1
        elif status in ("illegible", "no_ocr"):
            s["no_ocr"] += 1
        elif status == "error":
            s["errors"] += 1

    def skip_if_done(self, index, media_file) -> bool:
        """Reprise : media deja traite -> compte dans le resume et saute."""
        prev = self.done_map.get(self.rel(media_file)) if self.resume else None
        if prev is None:
            return False
        status = prev.get("status", "success")
        passages_info = prev.get("passages") or []
        self._count(status, passages_info)
        numbers = ", ".join(p["number"] for p in passages_info if p.get("number")) or None
        self.emit("video_done", index=index, total=self.summary["total"],
                  video_name=media_file.name, status=status, number=numbers,
                  passages=len(passages_info), elapsed="déjà fait", skipped=True,
                  doubt=self._has_doubt(status, passages_info))
        return True

    def error(self, index, media_file, message):
        self.summary["errors"] += 1
        self.emit("video_error", index=index, total=self.summary["total"],
                  video_name=media_file.name, error=message)

    def complete(self, index, media_file, started, status, passages_info, number, n_passages):
        """Media traite ENTIEREMENT : compte, notifie l'UI et le memorise pour
        la reprise (un media interrompu n'arrive jamais ici -> refait ensuite)."""
        self._count(status, passages_info)
        self.summary["processed"] += 1
        elapsed = perf_counter() - started
        self.emit("video_done", index=index, total=self.summary["total"],
                  video_name=media_file.name, status=status, number=number,
                  passages=n_passages, elapsed=format_elapsed(elapsed),
                  doubt=self._has_doubt(status, passages_info))
        self.done_map[self.rel(media_file)] = {
            "status": status,
            "passages": passages_info,
            "elapsed_seconds": round(elapsed, 2),
        }
        save_progress(self.output_path, self.done_map)
        self._measure(media_file, status, passages_info, elapsed)

    def _measure(self, media_file, status, passages_info, elapsed):
        rec = self.media_perf
        if rec is None:
            return
        for k, v in rec.stages.items():
            self.session_perf.stages[k] = self.session_perf.stages.get(k, 0.0) + v
        for k, v in rec.counts.items():
            self.session_perf.count(k, v)
        self.measures["medias"][self.rel(media_file)] = {
            "statut": status,
            "passages": passages_info,
            "temps_s": round(elapsed, 3),
            "session": len(self.measures["sessions"]),
            **rec.to_dict(),
        }
        save_measures(self.output_path, self.measures)

    def finish(self) -> dict:
        # Recap CSV (numero -> media/timecode/dossier/clip), meme apres un arret.
        recap = write_recap_csv(self.output_path, self.done_map)
        if recap:
            self.summary["recap_csv"] = recap
            self.emit("info", message=f"Récap écrit : {RECAP_FILE}")
        self.summary["elapsed_seconds"] = round(perf_counter() - self.started, 3)
        self._finish_measures()
        self.emit("finished", summary=self.summary,
                  elapsed=format_elapsed(self.summary["elapsed_seconds"]))
        return self.summary


    def _finish_measures(self):
        s = self.session
        s["fin"] = datetime.now().isoformat(timespec="seconds")
        s["duree_s"] = self.summary["elapsed_seconds"]
        s["medias_traites"] = self.summary["processed"]
        s["arret"] = self.summary["stopped"]
        save_measures(self.output_path, self.measures)
        stages = dict(self.session_perf.stages)
        if not stages:
            return
        load = sum(self.load_perf.stages.values())
        self.emit("info", message=f"Temps par étape : {perf.breakdown_line(stages)} "
                                  f"(+ chargement des modèles {load:.0f} s) — détail : {MEASURES_FILE}")
        c = self.session_perf.counts
        self.emit("info", message=(
            f"Compteurs : {c.get('images_decodees', 0)} images décodées, "
            f"{c.get('images_apex', 0)} passées dans Apex, "
            f"{c.get('crops_ocr', 0)} zones lues par l'OCR ({c.get('appels_ocr', 0)} appels)"))


def _make_cfg(sharpness_min, min_distinct_frames, ocr_min_confidence, top_k_candidates,
              startlist_strict, early_accept, fast_variants, recognition_only) -> dict:
    return {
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


def _yolo_candidates(frame, result, yolo_conf, frame_index) -> list:
    """Crops candidats (numeros detectes par YOLO) d'une image."""
    candidates = []
    for box, conf in zip(result.boxes.xyxy, result.boxes.conf):
        yc = float(conf)
        if yc < yolo_conf:
            continue
        x1, y1, x2, y2 = map(int, box[:4])
        crop = frame[y1:y2, x1:x2].copy()
        if crop.size == 0:
            continue
        candidates.append({
            "frame_index": frame_index, "crop": crop, "yolo_conf": yc,
            "area": (x2 - x1) * (y2 - y1), "sharpness": laplacian_sharpness(crop),
            "bbox": [x1, y1, x2, y2],
        })
    return candidates


def _passage_record(p, folder, clip) -> dict:
    return {
        "number": p.get("detected_number"),
        "reliable": bool(p.get("reliable")),
        "timecode": p.get("timecode"),
        "start_sec": round(p.get("start_sec", 0.0), 2),
        "end_sec": round(p.get("end_sec", 0.0), 2),
        "folder": folder,
        "clip": clip,
    }


# ── Pipeline VIDÉO ─────────────────────────────────────────────────────────────
def _analyze_video(run, video_file, base_name, det, sampling, stop_event, debug):
    """Parcourt la video, regroupe les detections en passages (une voiture qui
    passe) et decide le numero de chacun.

    Renvoie (passages, duree_s), ou None si la video ne s'ouvre pas. Sur un
    arret demande en cours de route, marque run.summary["stopped"] et ne decide
    AUCUN passage : classer sur une analyse partielle rangerait une video
    multi-voitures sous le 1er numero vu."""
    with perf.stage("decodage"):
        cap = cv2.VideoCapture(str(video_file))
    if not cap.isOpened():
        return None

    fps = cap.get(cv2.CAP_PROP_FPS)
    if not fps or fps <= 0:
        fps = 25.0
    skip_with = max(1, sampling["frame_step"])
    # Mode adaptatif : cadence d'analyse constante (frames/s) quel que soit le
    # fps source -> comportement homogene 25/30/50 fps.
    if sampling["target_fps"] > 0:
        skip_with = max(1, round(fps / sampling["target_fps"]))
    skip_no = max(skip_with, 8)  # sans detection, on avance plus vite
    gap_frames = max(1, int(sampling["gap_seconds"] * fps))
    tmp_path = _make_ocr_tmp_path()

    debug_dir = video_debug = None
    if debug:
        debug_dir = run.output_path / "_DEBUG" / base_name
        debug_dir.mkdir(parents=True, exist_ok=True)
        video_debug = {"video": video_file.name, "fps": round(fps, 2), "passages": []}

    def write_debug():
        with open(debug_dir / "analyse.json", "w", encoding="utf-8") as f:
            json.dump(video_debug, f, ensure_ascii=False, indent=2, default=str)

    passages = []
    current = []
    state = {"last_det": None, "idx": 0}

    def close_passage():
        if not current:
            return
        if len({c["frame_index"] for c in current}) >= sampling["min_passage_frames"]:
            perf.count("passages_analyses")
            with perf.stage("decision"):
                summaries = _process_passage(list(current), fps, det["ocr"], det["startlist"],
                                             det["cfg"], tmp_path, debug=debug)
            for summ in summaries:
                state["idx"] += 1
                summ["passage_index"] = state["idx"]
                summ["file_stem"] = f"{base_name}_p{state['idx']:02d}_{summ['timecode']}"
                passages.append(summ)
                if debug and "debug" in summ:
                    summ["debug"]["passage_index"] = state["idx"]
                    video_debug["passages"].append(summ["debug"])
                    write_debug()  # incremental : survit a un arret en cours de route
        current.clear()

    frame_index = 0
    skip = skip_with
    try:
        while True:
            if stop_event is not None and stop_event.is_set():
                run.summary["stopped"] = True
                break
            # grab() decode sans convertir l'image ; retrieve() ne la convertit
            # que pour les images analysees (memes pixels que read(), plus vite).
            with perf.stage("decodage"):
                ret = cap.grab()
            if not ret:
                break
            frame_index += 1
            if frame_index % skip != 0:
                continue
            with perf.stage("decodage"):
                ret, frame = cap.retrieve()
            if not ret:
                break

            perf.count("images_apex")
            with perf.stage("apex"):
                result = det["model"](frame, verbose=False, imgsz=det["imgsz"], conf=det["conf"],
                                      **det["infer_kwargs"])[0]
            if len(result.boxes.xyxy) == 0:
                skip = skip_no
                if (sampling["multi_passage"] and current and state["last_det"] is not None
                        and (frame_index - state["last_det"]) > gap_frames):
                    close_passage()
                continue

            skip = skip_with
            perf.count("images_avec_detection")
            with perf.stage("recadrage"):
                candidates = _yolo_candidates(frame, result, det["conf"], frame_index)
            perf.count("zones_detectees", len(candidates))
            if debug:
                with perf.stage("debug"):
                    # Mode diagnostic : la frame entiere (reference) + CHAQUE crop YOLO.
                    cv2.imwrite(str(debug_dir / f"f{frame_index:05d}_FULL.jpg"), frame)
                    for cand in candidates:
                        x1, y1 = cand["bbox"][:2]
                        cand["debug_id"] = f"f{frame_index:05d}_x{x1}y{y1}"
                        cand["debug_file"] = f"{cand['debug_id']}_yolo{cand['yolo_conf']:.2f}.jpg"
                        cv2.imwrite(str(debug_dir / cand["debug_file"]), cand["crop"])
            current.extend(candidates)
            state["last_det"] = frame_index

            if not sampling["multi_passage"] and len(current) > 400:
                current[:] = sorted(current, key=lambda c: (c["yolo_conf"], c["area"]),
                                    reverse=True)[:400]
        if not run.summary["stopped"]:
            close_passage()
    finally:
        cap.release()
        perf.count("images_decodees", frame_index)
        if tmp_path.exists():
            tmp_path.unlink()

    if debug and not run.summary["stopped"]:
        write_debug()
        run.emit("info", message=f"[debug] crops + analyse.json écrits dans {debug_dir}")
    return passages, frame_index / fps


def _store_video(run, video_file, base_name, passages, duration, out):
    """Range la video analysee : crops + frame complete par passage, puis la
    video (entiere ou decoupee en clips). Renvoie
    (statut, passages_memorises, numero_affiche, nb_passages)."""
    # Un meme vehicule peut etre scinde en morceaux (breve perte de detection),
    # dont certains illisibles ("50"->illisible->"103") : voir _merge_passages().
    fused = _merge_passages(passages, out["gap_seconds"])
    detected = [p for p in fused if p.get("detected_number")]
    illegible = [p for p in fused if not p.get("detected_number") and p.get("illegible")]
    # Occlusions plus longues que la fenetre standard, bornees dans le temps.
    if len(detected) > 1:
        detected = _merge_distant_same_number(detected)
    # Tous les passages retenus, lisibles OU NON : une voiture illisible dans
    # une video qui en contient d'autres ne doit pas disparaitre du resultat.
    targets = sorted(detected + illegible, key=lambda p: p["start_sec"])

    if not targets:
        if out["video_output"]:
            _transfer(video_file, run.no_result_dir / video_file.name, out["move"])
        return "no_ocr", [], None, 0

    for p in targets:
        number = p.get("detected_number")
        if number is None:
            # Voiture vue, numero illisible : dossier au nom de la video
            # (_A_VERIFIER/_ILLISIBLE/<nom_video>/).
            folder = run.output_path / DOUBT_FOLDER / "_ILLISIBLE" / base_name
        elif p.get("reliable"):
            folder = run.output_path / number
        else:
            folder = run.output_path / DOUBT_FOLDER / number
        folder.mkdir(parents=True, exist_ok=True)
        if p.get("crop_img") is not None:
            cv2.imwrite(str(folder / f"{p['file_stem']}.jpg"), p["crop_img"])
        # Frame ENTIERE (pour la review IA : evite les mauvais crops).
        save_full_frame(video_file, p.get("best_frame_index"), folder / f"{p['file_stem']}_full.jpg")
        p["folder_path"] = str(folder)

    if out["video_output"]:
        def clip_window(p):
            start = max(0.0, p["start_sec"] - out["margin"])
            end = p["end_sec"] + out["margin"]
            return start, (min(end, duration) if duration else end)

        whole = len(targets) == 1
        if whole and out["multi_passage"] and duration:
            start, end = clip_window(targets[0])
            whole = duration - (end - start) <= SINGLE_PASSAGE_WHOLE_VIDEO_SLACK_SEC
        if whole:
            p = targets[0]
            p["video_output"] = str(_transfer(
                video_file, Path(p["folder_path"]) / video_file.name, out["move"]))
        else:
            for p in targets:
                start, end = clip_window(p)
                clip_path = os.path.join(p["folder_path"], f"{p['file_stem']}{video_file.suffix}")
                if out["has_ffmpeg"] and extract_clip(str(video_file), start, max(0.1, end - start), clip_path):
                    p["video_output"] = clip_path
                else:
                    p["video_output"] = str(_transfer(
                        video_file, Path(p["folder_path"]) / video_file.name, move=False))
            if out["move"]:
                # Chaque passage a son propre clip : supprimer l'original
                # effacerait les images hors passages -> on le conserve.
                run.emit("info", message=f"{video_file.name} : {len(targets)} passage(s) découpé(s) "
                                         f"en clips, original conservé dans l'entrée.")

    for p in targets:
        run.emit("passage_done", video_name=video_file.name,
                 passage_index=p["passage_index"],
                 number=p.get("detected_number") or "illisible",
                 timecode=p["timecode"], reliable=bool(p.get("reliable")),
                 absorbed=sorted(set(p.get("absorbed") or []) - {p.get("detected_number")}))
    records = [_passage_record(p, p["folder_path"], p.get("video_output")) for p in targets]
    if detected:
        numbers = ", ".join(p["detected_number"] for p in detected)
        return "success", records, numbers, len(targets)
    return "illegible", records, "illisible", len(targets)


# ── Pipeline PHOTOS ─────────────────────────────────────────────────────────────
# Une photo = UNE SEULE image : le vote multi-frames de la video (numero vu
# sur N frames distinctes) n'a pas de sens ici - applique tel quel, il
# envoyait quasiment toutes les photos dans _A_VERIFIER (1 frame < 2 frames
# mini, et une confiance MOYENNE sur toutes les variantes d'image, tiree vers
# le bas par les variantes binarisees).
#
# A la place, chaque zone detectee par YOLO est lue avec plusieurs variantes
# d'image (gris, contraste, seuils...) et la fiabilite repose sur :
#   - l'ACCORD entre variantes (2 pretraitements differents lisent la meme
#     chose = lecture solide), ou une seule lecture tres nette ;
#   - l'absence d'hesitation (aucun autre numero valide lu aussi souvent sur
#     la meme zone, ex. 13 / 18) ;
#   - la liste des engages quand elle est fournie (elle fait autorite, et un
#     numero hors liste reste douteux).
# Une photo peut montrer plusieurs voitures : chaque numero FIABLE lu sur une
# zone differente recoit sa copie de la photo.
PHOTO_MAX_BOXES = 6             # zones YOLO lues au plus par photo (les plus sures)
PHOTO_SURE_CONF = 0.90          # une lecture a ce niveau suffit seule...
PHOTO_AGREE_CONF = 0.70         # ...sinon >= 2 variantes d'accord, meilleure >= ce seuil
PHOTO_AGREE_MIN_VARIANTS = 2


def _read_photo_boxes(candidates, ocr, startlist, cfg, tmp_path):
    """Lit chaque zone YOLO de la photo avec toutes les variantes d'image.
    Renvoie [{"candidate", "reads": {numero: {"variants": set, "best": float}}}]."""
    boxes = sorted(candidates, key=lambda c: (c["yolo_conf"], c["area"]), reverse=True)
    out = []
    for cand in boxes[:PHOTO_MAX_BOXES]:
        reads = {}
        for variant_name, variant_image in _ocr_variants(cand["crop"], cfg):
            for raw_text, score in _ocr_variant(ocr, cfg, tmp_path, variant_image):
                number, conf = normalize_text(raw_text), float(score)
                if not number or conf < cfg["ocr_min_confidence"]:
                    continue
                if startlist and cfg["startlist_strict"] and number not in startlist:
                    continue
                r = reads.setdefault(number, {"variants": set(), "best": 0.0})
                r["variants"].add(variant_name)
                r["best"] = max(r["best"], conf)
        out.append({"candidate": cand, "reads": reads})
    return out


def _photo_verdict(boxes, startlist):
    """Decision (sans IO) a partir des lectures de _read_photo_boxes.

    Renvoie la liste des numeros a retenir, du plus sur au moins sur :
    [{"number", "reliable", "crop", "agree", "best_conf", "in_startlist"}].
    Vide = photo illisible. Seul le 1er peut etre douteux : un numero
    secondaire (2e voiture) n'est garde que s'il est fiable, pour ne pas
    dupliquer la photo sur des lectures parasites."""
    per_number = {}
    for box in boxes:
        valid = {n: r for n, r in box["reads"].items()
                 if is_valid_number(n) or (startlist and n in startlist)}
        if not valid:
            continue
        # Numero de la zone : le plus d'accord entre variantes, puis la liste
        # des engages, puis la meilleure confiance.
        ranked = sorted(valid.items(), key=lambda kv: (
            len(kv[1]["variants"]), bool(startlist and kv[0] in startlist), kv[1]["best"]),
            reverse=True)
        number, read = ranked[0]
        agree, best = len(read["variants"]), read["best"]
        in_startlist = bool(startlist) and number in startlist
        hesitant = any(len(r["variants"]) >= agree for _n, r in ranked[1:])
        if startlist:
            reliable = in_startlist and not hesitant
        else:
            reliable = not hesitant and (
                best >= PHOTO_SURE_CONF
                or (agree >= PHOTO_AGREE_MIN_VARIANTS and best >= PHOTO_AGREE_CONF))
        entry = per_number.get(number)
        score = (reliable, in_startlist, agree, best * box["candidate"]["yolo_conf"])
        if entry is None or score > entry["_score"]:
            n_boxes = entry["_boxes"] if entry else 0
            per_number[number] = entry = {
                "number": number, "reliable": reliable, "crop": box["candidate"]["crop"],
                "agree": agree, "best_conf": round(best, 4), "in_startlist": in_startlist,
                "_score": score, "_boxes": n_boxes,
            }
        entry["_boxes"] += 1

    for entry in per_number.values():
        # Meme numero lu sur 2 zones (avant + portiere) : deux lectures
        # independantes concordantes -> fiable (hors liste des engages, qui
        # garde le dernier mot quand elle existe).
        if entry["_boxes"] >= 2 and (not startlist or entry["in_startlist"]):
            entry["reliable"] = True
    ranked = sorted(per_number.values(),
                    key=lambda e: (e["_score"][0], e["_boxes"]) + e["_score"][1:], reverse=True)
    kept = ranked[:1] + [e for e in ranked[1:] if e["reliable"]]
    for e in kept:
        e.pop("_score", None)
        e.pop("_boxes", None)
    return kept


def _decide_photo(candidates, ocr, startlist, cfg, tmp_path):
    return _photo_verdict(_read_photo_boxes(candidates, ocr, startlist, cfg, tmp_path),
                          startlist)


def _store_photo(run, photo_file, base_name, candidates, det, move, tmp_path):
    """Decide le(s) numero(s) de la photo et la range. Renvoie
    (statut, passages_memorises, numero_affiche, nb_passages)."""
    if not candidates:
        _transfer(photo_file, run.no_result_dir / photo_file.name, move)
        return "no_ocr", [], None, 0

    numbers = _decide_photo(candidates, det["ocr"], det["startlist"], det["cfg"], tmp_path)

    if not numbers:
        # YOLO a vu quelque chose mais l'OCR est illisible. Un sous-dossier par
        # photo (comme en video) : gather_crops() de review_ai attend une
        # STRUCTURE EN SOUS-DOSSIERS sous _ILLISIBLE.
        best = max(candidates, key=lambda c: c["sharpness"] * c["yolo_conf"])
        illeg_dir = run.output_path / DOUBT_FOLDER / "_ILLISIBLE" / base_name
        illeg_dir.mkdir(parents=True, exist_ok=True)
        dest = _transfer(photo_file, illeg_dir / photo_file.name, move)
        cv2.imwrite(str(dest.with_name(f"{dest.stem}_crop.jpg")), best["crop"])
        return "illegible", [{"number": None, "reliable": False, "timecode": None,
                              "folder": str(illeg_dir), "clip": None}], "illisible", 1

    records = []
    for i, entry in enumerate(numbers):
        number = entry["number"]
        folder = run.output_path / (number if entry["reliable"] else os.path.join(DOUBT_FOLDER, number))
        folder.mkdir(parents=True, exist_ok=True)
        # Plusieurs voitures : copies d'abord, deplacement (si demande) en dernier.
        dest = _transfer(photo_file, folder / photo_file.name, move and i == len(numbers) - 1)
        # Crop nomme d'apres la photo REELLEMENT ecrite (dedupliquee si besoin) :
        # deux IMG_0001.jpg de cartes differentes ne partagent pas le meme crop.
        if entry.get("crop") is not None:
            cv2.imwrite(str(dest.with_name(f"{dest.stem}_crop.jpg")), entry["crop"])
        records.append({"number": number, "reliable": entry["reliable"], "timecode": None,
                        "folder": str(folder), "clip": str(dest)})
    return "success", records, ", ".join(e["number"] for e in numbers), len(numbers)


# ── Points d'entree (videos, photos, ou les deux melangees) ─────────────────────
def _process_video(run, index, total, video_file, det, sampling, out, stop_event, debug):
    """Analyse + range une video. Renvoie False si un arret a ete demande en
    cours de video (rien n'est ecrit : elle sera refaite a la reprise)."""
    started = perf_counter()
    run.emit("video_start", index=index, total=total, video_name=video_file.name)
    base_name = run.base_name(video_file)
    analysis = _analyze_video(run, video_file, base_name, det, sampling, stop_event, debug)
    if run.summary["stopped"]:
        run.emit("stopped", message="Arret demande par l'utilisateur")
        return False
    if analysis is None:
        run.error(index, video_file, "Impossible d'ouvrir la video")
        return True
    passages, duration = analysis
    perf.note("duree_video_s", round(duration, 3))
    with perf.stage("rangement"):
        status, records, number, n_passages = _store_video(
            run, video_file, base_name, passages, duration, out)
    run.complete(index, video_file, started, status, records, number, n_passages)
    return True


def _process_photo(run, index, total, photo_file, det, move, tmp_path):
    """Analyse + range une photo."""
    started = perf_counter()
    run.emit("video_start", index=index, total=total, video_name=photo_file.name)
    with perf.stage("decodage"):
        frame = cv2.imread(str(photo_file))
    if frame is None:
        run.error(index, photo_file, "Image illisible")
        return
    perf.count("images_apex")
    try:
        with perf.stage("apex"):
            result = det["model"](frame, verbose=False, imgsz=det["imgsz"], conf=det["conf"],
                                  **det["infer_kwargs"])[0]
    except Exception as exc:
        log.exception("YOLO a echoue sur %s", photo_file)
        run.error(index, photo_file, str(exc))
        return
    with perf.stage("recadrage"):
        candidates = _yolo_candidates(frame, result, det["conf"], frame_index=0)
    perf.count("zones_detectees", len(candidates))
    with perf.stage("decision"):
        status, records, number, n_passages = _store_photo(
            run, photo_file, run.base_name(photo_file), candidates, det, move, tmp_path)
    run.complete(index, photo_file, started, status, records, number, n_passages)




def _run_pipeline(media, input_dir, output_dir, model_path, *, frame_step, target_analyze_fps,
                  resume, yolo_conf, yolo_imgsz, sharpness_min, min_distinct_frames,
                  ocr_min_confidence, top_k_candidates, multi_passage, passage_gap_seconds,
                  min_passage_distinct_frames, startlist_path, startlist_strict, video_output,
                  video_margin_seconds, move, ocr_choice, early_accept, fast_variants,
                  recognition_only, debug, on_event, stop_event) -> dict:
    """Moteur commun aux videos (media="video") et aux photos (media="photo")."""
    run = _Run(input_dir, output_dir, model_path, resume, on_event,
               "photo" if media == "photo" else "vidéo")
    cfg = _make_cfg(sharpness_min, min_distinct_frames, ocr_min_confidence, top_k_candidates,
                    startlist_strict, early_accept, fast_variants, recognition_only)
    # Multi-passages : un passage peut contenir plusieurs voitures qui se
    # suivent sans trou de detection -> on autorise sa scission par numero.
    cfg["split_passages"] = multi_passage
    extensions = PHOTO_EXTENSIONS if media == "photo" else VIDEO_EXTENSIONS
    sampling = out = None
    if media != "photo":
        has_ffmpeg = ffmpeg_available()
        if video_output and not has_ffmpeg:
            run.emit("info", message="ffmpeg absent: découpe de clips désactivée (vidéos copiées entières).")
        target_fps = target_analyze_fps if target_analyze_fps and target_analyze_fps > 0 else 0.0
        if target_fps:
            run.emit("info", message=f"Échantillonnage adaptatif : ~{target_fps:g} frames "
                                     f"analysées/seconde (frame_step calculé selon le fps de chaque vidéo)")
        else:
            run.emit("info", message=f"Échantillonnage fixe : 1 frame sur {max(1, frame_step)}")
        sampling = {"frame_step": frame_step, "target_fps": target_fps,
                    "multi_passage": multi_passage, "gap_seconds": passage_gap_seconds,
                    "min_passage_frames": min_passage_distinct_frames}
        out = {"video_output": video_output, "move": move, "margin": video_margin_seconds,
               "has_ffmpeg": has_ffmpeg, "gap_seconds": passage_gap_seconds,
               "multi_passage": multi_passage}

    run.session.update({
        "mode": media, "entree": str(run.input_path),
        "parametres": {
            "frame_step": frame_step, "target_analyze_fps": target_analyze_fps,
            "yolo_conf": yolo_conf, "yolo_imgsz": yolo_imgsz,
            "sharpness_min": sharpness_min, "min_distinct_frames": min_distinct_frames,
            "ocr_min_confidence": ocr_min_confidence, "top_k_candidates": top_k_candidates,
            "multi_passage": multi_passage, "passage_gap_seconds": passage_gap_seconds,
            "min_passage_distinct_frames": min_passage_distinct_frames,
            "startlist": Path(startlist_path).name if startlist_path else None,
            "startlist_strict": startlist_strict, "video_output": video_output,
            "video_margin_seconds": video_margin_seconds, "move": move,
            "ocr_choice": ocr_choice, "early_accept": early_accept,
            "fast_variants": fast_variants, "recognition_only": cfg["recognition_only"],
            "debug": debug, "resume": resume,
        },
    })

    files = run.list_media(extensions)
    queue = list(enumerate(files, start=1))
    todo = [f for f in files if not (resume and run.rel(f) in run.done_map)]
    workers = sort_workers.worker_count(len(todo)) if media == "video" and not debug else 1
    if workers > 1 and not (stop_event is not None and stop_event.is_set()):
        for position, done_file in enumerate((f for f in files if f not in set(todo)), start=1):
            run.skip_if_done(position, done_file)
        setup = {"loader": _load_yolo_and_ocr, "model_file": run.model_file,
                 "ocr_choice": ocr_choice, "recognition_only": recognition_only, "cfg": cfg,
                 "startlist_path": startlist_path, "startlist_strict": startlist_strict,
                 "yolo_imgsz": yolo_imgsz, "yolo_conf": yolo_conf, "sampling": sampling,
                 "output_path": run.output_path}
        left = sort_workers.run_videos(run, todo, setup, workers, out, stop_event)
        queue = list(enumerate(left, start=len(files) - len(left) + 1))
        if not queue:
            return run.finish()

    model, infer_kwargs, ocr, yolo_imgsz, startlist = run.load_models(
        cfg, ocr_choice, recognition_only, startlist_path, startlist_strict, yolo_imgsz)
    det = {"model": model, "infer_kwargs": infer_kwargs, "imgsz": yolo_imgsz, "conf": yolo_conf,
           "ocr": ocr, "startlist": startlist, "cfg": cfg}
    run.session["parametres"]["yolo_imgsz"] = yolo_imgsz
    tmp_path = _make_ocr_tmp_path()
    try:
        for index, media_file in queue:
            if run.stop_requested(stop_event):
                break
            if run.skip_if_done(index, media_file):
                continue
            run.media_perf = perf.Recorder()
            with perf.recording(run.media_perf):
                if media == "photo":
                    _process_photo(run, index, len(files), media_file, det, move, tmp_path)
                elif not _process_video(run, index, len(files), media_file, det, sampling,
                                        out, stop_event, debug):
                    break
            run.media_perf = None
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    return run.finish()


def run_basic_pipeline(
    input_dir: str,
    output_dir: str,
    model_path: str,
    frame_step: int = 3,
    target_analyze_fps: float = 0.0,
    resume: bool = True,
    yolo_conf: float = 0.20,
    yolo_imgsz: int = 512,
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
    """Tri de videos."""
    return _run_pipeline(
        "video", input_dir, output_dir, model_path, frame_step=frame_step,
        target_analyze_fps=target_analyze_fps, resume=resume, yolo_conf=yolo_conf,
        yolo_imgsz=yolo_imgsz, sharpness_min=sharpness_min,
        min_distinct_frames=min_distinct_frames, ocr_min_confidence=ocr_min_confidence,
        top_k_candidates=top_k_candidates, multi_passage=multi_passage,
        passage_gap_seconds=passage_gap_seconds,
        min_passage_distinct_frames=min_passage_distinct_frames,
        startlist_path=startlist_path, startlist_strict=startlist_strict,
        video_output=video_output, video_margin_seconds=video_margin_seconds,
        move=move_video, ocr_choice=ocr_choice, early_accept=early_accept,
        fast_variants=fast_variants, recognition_only=recognition_only, debug=debug,
        on_event=on_event, stop_event=stop_event)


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
    """Tri de photos seules. min_distinct_frames / top_k / early_accept sont
    sans effet : la decision est propre au mode photo (voir _photo_verdict)."""
    return _run_pipeline(
        "photo", input_dir, output_dir, model_path, frame_step=3, target_analyze_fps=0.0,
        resume=resume, yolo_conf=yolo_conf, yolo_imgsz=yolo_imgsz, sharpness_min=sharpness_min,
        min_distinct_frames=1, ocr_min_confidence=ocr_min_confidence,
        top_k_candidates=top_k_candidates, multi_passage=False, passage_gap_seconds=2.0,
        min_passage_distinct_frames=2, startlist_path=startlist_path,
        startlist_strict=startlist_strict, video_output=True, video_margin_seconds=5.0,
        move=move_photo, ocr_choice=ocr_choice, early_accept=early_accept,
        fast_variants=fast_variants, recognition_only=recognition_only, debug=debug,
        on_event=on_event, stop_event=stop_event)
