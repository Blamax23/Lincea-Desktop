#!/usr/bin/env python3
"""Review IA du classement, après le tri — vérifie chaque crop avec Gemini Flash.

Principe : le tri local (YOLO + OCR) a deja range les vidéos par numero et
sauvegarde UN crop par vidéo. Ici, un VLM (Gemini 2.5 Flash) relit ce crop et :
  - confirme que le numero du dossier est correct,
  - sinon, deplace la vidéo (+ son crop) dans le bon dossier,
  - resout des illisibles (_A_VERIFIER/_ILLISIBLE) quand il y arrive.

Tout est fait EN MULTI-THREAD (1 appel API par crop, ~quelques centimes/rallye).

Avant de lancer : on verifie la connexion internet. Sans reseau -> on s'arrete
proprement (rien n'est modifie) et on peut relancer plus tard : les crops sont
sur le disque, la review est rejouable a volonte.

Clé API : variable d'environnement GEMINI_API_KEY (ou passee en argument).
Clé gratuite : https://aistudio.google.com/apikey (pas de NIF/carte requis).

Dependance : pip install google-genai

Usage CLI :
    export GEMINI_API_KEY=...
    python review_ai.py /chemin/vers/Output --workers 12
    python review_ai.py /chemin/vers/Output --dry-run      # n'ecrit/deplace rien
"""
import argparse
import csv
import os
import socket
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Optional

from log_setup import get_logger
from rallye_common import (VIDEO_EXTENSIONS as VIDEO_EXTS,
                           MEDIA_EXTENSIONS as MEDIA_EXTS,
                           normalize_number, is_valid_number, load_startlist,
                           is_sidecar_image)
log = get_logger("review_ai")

# Modèle vision, configurable via .env (GEMINI_MODEL). Défaut = flash (accessible
# sur la clé gratuite AI Studio). "gemini-2.5-pro" est meilleur MAIS souvent
# inaccessible/quota nul en gratuit -> ne le mets que si ta clé a la facturation.
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
COST_PER_IMAGE = 0.0015 if "pro" in GEMINI_MODEL else 0.0001  # estimation $ / image

PROMPT = (
    "Cette photo montre une scène de rallye. Repère la voiture et lis son NUMÉRO "
    "DE COURSE (1 à 3 chiffres, parfois suivi d'une seule lettre), généralement "
    "peint sur la portière ou le capot. COMPTE bien les chiffres : distingue 4, 44 "
    "et 444, et n'en ajoute jamais. Réponds UNIQUEMENT par le numéro, sans phrase "
    "ni ponctuation. Si tu ne vois AUCUN numéro lisible (pas de voiture, voiture "
    "de dos, numéro masqué, coupé ou trop flou), réponds EXACTEMENT: X"
)


# normalize_number / is_valid_number importes depuis rallye_common.py (seule
# source de verite, partagee avec engine.py et build_yolo_dataset.py -
# c'est justement leur divergence qui a cause le bug "17B" accepte ici mais
# rejete par le moteur).

# ── Connexion internet ───────────────────────────────────────────────────────
def has_internet(host: str = "generativelanguage.googleapis.com", port: int = 443,
                 timeout: float = 5.0) -> bool:
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True
    except OSError:
        return False


NO_RESULT_FOLDER = "_SANS_RESULTAT"


def _base_jpgs(folder: Path):
    """Les .jpg à reviewer dans un dossier = les crops de base, SANS :
    - les frames complètes `*_full.jpg` (mode vidéo, servent à l'envoi au VLM) ;
    - la photo SOURCE d'un crop photo (mode photo : si `<stem>_crop.jpg` existe,
      `<stem>.jpg` est la photo d'origine, pas un crop -> on ne la review pas
      une 2e fois comme si c'en etait un, sinon double appel VLM par photo)."""
    for jpg in sorted(folder.glob("*.jpg")):
        if jpg.name.endswith("_full.jpg"):
            continue
        if not jpg.name.endswith("_crop.jpg") and (folder / f"{jpg.stem}_crop.jpg").is_file():
            continue
        yield jpg


def _sample_middle_frame(video_path: Path, out_path: Path) -> bool:
    """Extrait une frame au milieu d'une vidéo (pour reviewer un _SANS_RESULTAT)."""
    try:
        import cv2
    except Exception:
        return False
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return False
    try:
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, n // 2))
        ok, frame = cap.read()
        if ok and frame is not None:
            cv2.imwrite(str(out_path), frame)
            return True
    except Exception:
        log.exception("Echec extraction d'une frame de %s", video_path)
    finally:
        cap.release()
    return False


# ── Collecte des elements a verifier ─────────────────────────────────────────
def gather_crops(output_path: Path, doubts_only: bool = False):
    """[(image_path, current_number|None, kind)] sur TOUS les dossiers pertinents.

    On liste le crop de base ; l'envoi au VLM utilisera la frame COMPLÈTE
    `*_full.jpg` si elle existe (voir handle). _SANS_RESULTAT est aussi couvert :
    on échantillonne une frame au milieu de la vidéo pour donner au VLM une
    dernière chance de lire un numéro que YOLO aurait manqué.

    doubts_only=True : ne verifie QUE les douteux (_A_VERIFIER + _ILLISIBLE).
    """
    items = []
    if not doubts_only:
        for d in sorted(output_path.iterdir()):
            if not d.is_dir() or d.name.startswith("_"):
                continue  # dossiers de numeros "propres"
            for crop in _base_jpgs(d):
                items.append((crop, d.name, "number"))
    doubt = output_path / "_A_VERIFIER"
    if doubt.exists():
        for sub in sorted(doubt.iterdir()):
            if not sub.is_dir():
                continue
            if sub.name == "_ILLISIBLE":
                for vidfolder in sorted(sub.iterdir()):
                    if vidfolder.is_dir():
                        for crop in _base_jpgs(vidfolder):
                            items.append((crop, None, "illegible"))
            else:
                for crop in _base_jpgs(sub):
                    items.append((crop, sub.name, "doubt"))
    # _SANS_RESULTAT : médias où YOLO n'a rien vu -> on tente quand même le VLM
    # (une photo est envoyée telle quelle, une vidéo via une frame du milieu).
    nores = output_path / NO_RESULT_FOLDER
    if not doubts_only and nores.exists():
        for v in sorted(nores.iterdir()):
            if (v.is_file() and v.suffix.lower() in _VLM_MIME
                    and not is_sidecar_image(v)):
                items.append((v, None, "no_result"))
            elif v.is_file() and v.suffix.lower() in VIDEO_EXTS:
                frame_img = v.with_name(v.stem + "_full.jpg")
                if not frame_img.exists():
                    _sample_middle_frame(v, frame_img)
                if frame_img.exists():
                    items.append((frame_img, None, "no_result"))
    return items


def find_video_for_crop(crop_path: Path) -> Optional[Path]:
    """Retrouve le média source (vidéo OU photo) associé a un crop dans le meme dossier."""
    folder, stem = crop_path.parent, crop_path.stem
    # Le crop d'une photo est nomme "<stem>_crop.jpg" -> la photo source est "<stem>".
    photo_stem = stem[:-5] if stem.endswith("_crop") else stem
    for ext in MEDIA_EXTS:                       # 1) media de meme radical (video OU photo)
        cand = folder / f"{photo_stem}{ext}"
        if cand.exists() and cand.resolve() != crop_path.resolve():
            return cand
    media = [f for f in folder.iterdir()
             if f.suffix.lower() in MEDIA_EXTS and f.resolve() != crop_path.resolve()]
    for m in media:                              # 2) media entier dont le nom est dans le crop
        if m.stem in stem:
            return m
    return media[0] if len(media) == 1 else None  # 3) repli : un seul media dans le dossier


# ── Appel VLM ────────────────────────────────────────────────────────────────
# Formats d'image envoyables tels quels au VLM.
_VLM_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".png": "image/png", ".webp": "image/webp"}


def image_for_vlm(crop: Path) -> Path:
    """Image a envoyer au VLM pour ce crop : l'image ENTIERE plutot que le crop
    (un mauvais crop YOLO coupe parfois le numero).
    - video : la frame complete `<crop>_full.jpg` sauvee par le moteur ;
    - photo : la photo d'origine elle-meme (si son format est accepte)."""
    full = crop.with_name(crop.stem + "_full.jpg")
    if full.exists() and full != crop:
        return full
    if crop.stem.endswith("_crop"):
        source = find_video_for_crop(crop)
        if source is not None and source.suffix.lower() in _VLM_MIME:
            return source
    return crop


def read_number_vlm(client, crop_path: Path) -> str:
    from google.genai import types
    data = crop_path.read_bytes()
    mime = _VLM_MIME.get(crop_path.suffix.lower(), "image/jpeg")
    last_exc = None
    for attempt in range(4):  # retry/backoff (limites de débit, erreurs transitoires)
        try:
            resp = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=[
                    types.Part.from_bytes(data=data, mime_type=mime),
                    PROMPT,
                ],
            )
            return (resp.text or "").strip()
        except Exception as exc:
            last_exc = exc
            msg = str(exc).lower()
            # 429 / quota / rate : on attend plus longtemps ; sinon échec direct.
            if any(s in msg for s in ("429", "quota", "rate", "exhaust", "resource")):
                time.sleep(2.0 * (attempt + 1))
            else:
                break
    raise last_exc


# ── Review principale (multi-thread) ─────────────────────────────────────────
def review_output(
    output_dir: str,
    api_key: Optional[str] = None,
    workers: int = 4,
    move: bool = True,
    startlist: Optional[set] = None,
    doubts_only: bool = False,
    rpm: int = 10,
    on_event: Optional[Callable[[dict], None]] = None,
    stop_event: Optional[threading.Event] = None,
) -> dict:
    output_path = Path(output_dir)

    def emit(t, **kw):
        if on_event:
            on_event({"type": t, **kw})

    result = {"calls": 0, "ok": 0, "promoted": 0, "moved": 0, "flagged": 0, "unreadable": 0,
              "errors": 0, "last_error": "", "paused": False, "decisions": []}

    if not output_path.exists():
        emit("review_error", message=f"Dossier introuvable: {output_path}")
        return result

    # 1) Connexion internet
    emit("review_info", message="Vérification de la connexion internet...")
    if not has_internet():
        emit("review_no_internet",
             message="Pas de connexion internet. Review en pause — relance quand le réseau revient.")
        result["paused"] = True
        return result

    # 2) Clé + client
    api_key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        emit("review_error", message="Clé API absente (variable GEMINI_API_KEY).")
        return result
    try:
        from google import genai
    except ImportError:
        emit("review_error", message="Module manquant : pip install google-genai")
        return result
    client = genai.Client(api_key=api_key)

    items = gather_crops(output_path, doubts_only=doubts_only)
    emit("review_start", total=len(items))
    if not items:
        emit("review_done", calls=0, ok=0, moved=0, flagged=0, unreadable=0, errors=0)
        return result

    lock = threading.Lock()
    done = {"n": 0}

    # Limiteur de débit : respecte le quota (Flash gratuit ~15 appels/min). Sans ça,
    # les workers en rafale déclenchent des 429 en boucle et tout se bloque.
    rate_lock = threading.Lock()
    min_interval = 60.0 / max(1, rpm)
    next_slot = [0.0]

    def rate_limit():
        with rate_lock:
            now = time.monotonic()
            wait = next_slot[0] - now
            if wait > 0:
                time.sleep(wait)
            next_slot[0] = max(now, next_slot[0]) + min_interval

    # Détection de quota épuisé : si trop d'erreurs 429 d'affilée, on ARRÊTE tout
    # (inutile de griller 1000 appels qui échoueront tous).
    quota_dead = threading.Event()

    def handle(item):
        if (stop_event is not None and stop_event.is_set()) or quota_dead.is_set():
            return
        crop, current, kind = item
        image_path = image_for_vlm(crop)
        rate_limit()
        try:
            raw = read_number_vlm(client, image_path)
        except Exception as exc:
            msg = str(exc)
            is_quota = any(s in msg.lower() for s in ("429", "quota", "exhaust", "resource_exhausted"))
            with lock:
                result["errors"] += 1
                if not result.get("last_error"):
                    result["last_error"] = msg[:300]
                if is_quota:
                    result["_consec_quota"] = result.get("_consec_quota", 0) + 1
                    if result["_consec_quota"] >= 12 and not quota_dead.is_set():
                        quota_dead.set()
                        emit("review_quota", message=(
                            "Quota Gemini épuisé (429). Review interrompue. Solutions : "
                            "coche « Seulement les douteux », attends le reset quotidien, "
                            "ou active la facturation Google Cloud."))
            emit("review_item_error", crop=str(crop), error=msg[:300])
            return

        norm = normalize_number(raw)
        with lock:
            result["calls"] += 1
            result["_consec_quota"] = 0
            done["n"] += 1
            n_done = done["n"]

        # Decision
        dest = None
        if raw.strip().upper() == "X" or not norm or not is_valid_number(norm):
            decision = "illisible_vlm"
            with lock:
                result["unreadable"] += 1
        elif startlist and norm not in startlist:
            # Le VLM lit un numero hors-liste : on n'y touche pas (prudence).
            decision = "hors_liste"
            with lock:
                result["ok"] += 1
        elif current is not None and norm == current and kind == "doubt":
            # Numero douteux de l'OCR confirme par le VLM : deux lecteurs
            # independants sont d'accord -> on le range dans le dossier fiable
            # (sinon tout ce que l'IA confirme resterait "a verifier").
            decision = "confirme_fiable"
            dest = output_path / norm
            with lock:
                result["ok"] += 1
                result["promoted"] += 1
        elif current is not None and norm == current:
            decision = "confirme"
            with lock:
                result["ok"] += 1
        else:
            # Desaccord OCR vs VLM. Le VLM se trompe AUSSI (ex: lit "444" pour "44").
            # On ne remplace donc PAS aveuglement : on met en _A_VERIFIER pour
            # arbitrage humain. EXCEPTION : si une startlist confirme le numero du
            # VLM (et pas l'actuel), on fait confiance et on corrige direct.
            startlist_confirms = bool(startlist) and norm in startlist and (current not in startlist if startlist else True)
            if startlist_confirms:
                decision = "corrige"
                dest = output_path / norm
                with lock:
                    result["moved"] += 1
            else:
                decision = "a_verifier"
                dest = output_path / "_A_VERIFIER" / norm
                with lock:
                    result["flagged"] += 1
        if dest is not None and move:
            # Serialise les deplacements de fichiers entre threads : le
            # ThreadPoolExecutor traite plusieurs crops EN PARALLELE (le
            # but est de paralleliser l'attente reseau de l'appel Gemini,
            # pas les operations disque), mais si deux crops finissent
            # par cibler le MEME fichier de destination (meme nom dans le
            # meme dossier-numero), deux os.replace() concurrents peuvent
            # se marcher dessus et faire disparaitre silencieusement l'un
            # des deux fichiers source. Le verrou rend cette section
            # (recherche de la video associee + deplacements) atomique -
            # cout negligeable, c'est une operation disque rapide.
            with lock:
                dest.mkdir(parents=True, exist_ok=True)
                try:
                    if not is_sidecar_image(crop):
                        # Photo de _SANS_RESULTAT envoyee telle quelle :
                        # c'est le media lui-meme, rien d'autre a deplacer.
                        movable = [crop]
                    else:
                        video = find_video_for_crop(crop)
                        full_sib = crop.with_name(crop.stem + "_full.jpg")
                        movable = [crop]
                        if full_sib.exists() and full_sib != crop:
                            movable.append(full_sib)
                        if video:
                            movable.append(video)
                    for f in movable:
                        target = dest / f.name
                        if f.resolve() != target.resolve():
                            if target.exists():
                                # Collision de nom (rare) : un autre crop a
                                # deja pris ce nom de fichier dans ce dossier.
                                # On desambiguise plutot que d'ecraser -
                                # aucune donnee source n'est perdue.
                                target = dest / f"{target.stem}_{os.getpid()}_{id(f)}{target.suffix}"
                            os.replace(str(f), str(target))
                except Exception as exc:
                    emit("review_item_error", crop=str(crop), error=f"deplacement: {exc}")

        with lock:
            result["decisions"].append([str(crop), kind, current or "", raw, norm, decision])
        emit("review_progress", done=n_done, total=len(items),
             crop=crop.name, current=current, read=norm or raw, decision=decision)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futures = [ex.submit(handle, it) for it in items]
        for _ in as_completed(futures):
            if stop_event is not None and stop_event.is_set():
                break

    # Rapport CSV
    try:
        report = output_path / "_REVIEW_IA.csv"
        with open(report, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["crop", "type", "dossier_actuel", "lecture_vlm", "normalise", "decision"])
            w.writerows(result["decisions"])
        emit("review_info", message=f"Rapport écrit : {report}")
    except Exception as exc:
        log.exception("Echec ecriture du rapport _REVIEW_IA.csv")
        emit("review_error", message=f"Rapport _REVIEW_IA.csv non écrit : {exc}")

    if result["errors"] and result.get("last_error"):
        emit("review_info", message=f"Attention : {result['errors']} appels en erreur. "
                                    f"1re erreur : {result['last_error']}")
    emit("review_done", calls=result["calls"], ok=result["ok"], promoted=result["promoted"],
         moved=result["moved"],
         flagged=result["flagged"], unreadable=result["unreadable"], errors=result["errors"])
    return result


def main():
    ap = argparse.ArgumentParser(description="Review IA du classement (Gemini Flash, multi-thread).")
    ap.add_argument("output_dir", help="Dossier de sortie du tri (numéros + _A_VERIFIER)")
    ap.add_argument("--workers", type=int, default=4, help="Threads simultanés (défaut: 4)")
    ap.add_argument("--rpm", type=int, default=10, help="Appels/minute max (quota gratuit ~10-15)")
    ap.add_argument("--doubts-only", action="store_true",
                    help="Vérifie SEULEMENT les douteux (_A_VERIFIER) — bcp moins d'appels")
    ap.add_argument("--startlist", default=None, help="CSV/txt des engagés (optionnel)")
    ap.add_argument("--dry-run", action="store_true", help="Ne déplace rien, écrit juste le rapport")
    args = ap.parse_args()

    def log(e):
        t = e.get("type")
        if t == "review_progress":
            print(f"  [{e['done']}/{e['total']}] {e['crop']} : {e.get('current')} -> "
                  f"{e['read']} ({e['decision']})")
        elif t in ("review_info", "review_error", "review_no_internet", "review_start", "review_done"):
            print(e.get("message") or e)

    res = review_output(args.output_dir, workers=args.workers, move=not args.dry_run,
                        startlist=load_startlist(args.startlist), doubts_only=args.doubts_only,
                        rpm=args.rpm, on_event=log)
    if res["paused"]:
        sys.exit("Pause (pas d'internet). Relance la commande quand le réseau est revenu.")
    print(f"\nTerminé : {res['calls']} appels · {res['ok']} confirmés · "
          f"{res['moved']} corrigés · {res['flagged']} à vérifier · "
          f"{res['unreadable']} illisibles · {res['errors']} erreurs.")
    print(f"Coût estimé ({GEMINI_MODEL}) ≈ {res['calls'] * COST_PER_IMAGE:.3f} $  (rapport : _REVIEW_IA.csv)")


if __name__ == "__main__":
    main()
