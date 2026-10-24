"""TEMPORAIRE - A RETIRER AVANT LA MISE EN PRODUCTION.

Recolte des erreurs du moteur pour re-entrainer le modele : chaque fois
qu'un fichier est CORRIGE dans Verifier (rangé sous un autre numero, « Aucune
voiture », ou voiture ajoutee depuis « Sans resultat »), une COPIE de l'image
du numero (crop) et de l'image complete part dans un dossier commun, a
transmettre tel quel. L'utilisateur indique la CAUSE de l'erreur :
- « lecture » : la voiture etait bien trouvee, le numero mal lu (OCR) ;
- « detection » : la voiture ou la plaque mal trouvee (YOLO) -> la video est
  copiee aussi. « Aucune voiture » et « voiture ratee » sont toujours des
  erreurs de detection.

    ~/Lincea_corrections/
        videos/         C0004 - 12 vers 21 - detection - 20261024-153012.MP4
        crops/          C0004 - 12 vers 21 - detection - 20261024-153012.jpg
        images_full/    C0004 - 12 vers 21 - detection - 20261024-153012.jpg
        corrections.csv (date ; ancien ; nouveau ; cause ; fichiers ; dossier trie)

Les fichiers d'une correction ont le meme nom. Une confirmation
(« C'est bien le 12 ») n'est pas une erreur : rien n'est copie. « Annuler »
dans Verifier retire la copie. Pour retirer la fonction : supprimer ce module
et ses appels dans api.py (marques « TEMPORAIRE ») et le bouton
#v-corrections de l'interface.
"""
import csv
import shutil
import threading
from datetime import datetime
from pathlib import Path

from log_setup import get_logger
from rallye_common import PHOTO_EXTENSIONS, sidecars_of

log = get_logger("desktop")

ENABLED = True
ROOT = Path.home() / "Lincea_corrections"
FOLDERS = ("videos", "crops", "images_full")
CSV_NAME = "corrections.csv"
CSV_HEADER = ["date", "ancien", "nouveau", "cause", "video", "crop", "image_full", "dossier_trie"]
CAUSES = ("lecture", "detection")

DOUBT, NORES, ILLEGIBLE = "_A_VERIFIER", "_SANS_RESULTAT", "_ILLISIBLE"
NO_CAR = "aucune voiture"

_lock = threading.Lock()


def number_of(rel: str) -> str:
    """Numero que portait le fichier d'apres son dossier dans la sortie de tri."""
    parts = Path(rel).parts
    if not parts:
        return ""
    if parts[0] == DOUBT:
        return "illisible" if len(parts) > 1 and parts[1] == ILLEGIBLE else (parts[1] if len(parts) > 2 else "")
    if parts[0] == NORES:
        return NO_CAR
    return parts[0] if len(parts) > 1 else ""


def _safe(text: str) -> str:
    return "".join("_" if c in '<>:"/\\|?*' else c for c in text).strip() or "-"


def cause_of(old: str, new: str, chosen: str) -> str:
    """Cause retenue : celle choisie dans Verifier, sauf voiture inexistante ou
    ratee, toujours une erreur de detection."""
    if NO_CAR in (old, new):
        return "detection"
    return chosen if chosen in CAUSES else "lecture"


def record(sort_root, old_rel: str, new_rel: str, new_folder: str, cause: str = "lecture"):
    """Copie la correction (en arriere-plan) ; renvoie son identifiant (pour
    « Annuler »), ou None si ce n'en est pas une (confirmation, fonction coupee)."""
    if not ENABLED:
        return None
    old = number_of(old_rel)
    new = NO_CAR if new_folder == NORES else new_folder
    if not new or old.casefold() == new.casefold():
        return None
    cause = cause_of(old, new, cause)
    clip = Path(sort_root) / new_rel
    stamp = datetime.now()
    stem = _safe(f"{clip.stem} - {old} vers {new} - {cause} - {stamp:%Y%m%d-%H%M%S}")
    threading.Thread(target=_copy, args=(clip, stem, old, new, cause, stamp, Path(sort_root).name),
                     daemon=True, name="corrections").start()
    return stem


def _targets(clip: Path, with_video: bool):
    """[(fichier, sous-dossier)] : le crop, l'image complete et, pour une
    erreur de detection, la video. Une photo est son image complete."""
    photo = clip.suffix.lower() in PHOTO_EXTENSIONS
    out = [(clip, "images_full")] if photo else ([(clip, "videos")] if with_video else [])
    for side in sidecars_of(clip):
        out.append((side, "images_full" if side.stem.endswith("_full") else "crops"))
    return out


def _copy(clip: Path, stem: str, old: str, new: str, cause: str, stamp: datetime, sort_name: str):
    with _lock:
        try:
            names = {k: "" for k in FOLDERS}
            for src, sub in _targets(clip, with_video=cause == "detection"):
                dest = ROOT / sub / f"{stem}{src.suffix}"
                if dest.exists():                     # deux crops : on garde le premier
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                names[sub] = dest.name
            csv_path = ROOT / CSV_NAME
            new_file = not csv_path.exists()
            with open(csv_path, "a", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                if new_file:
                    w.writerow(CSV_HEADER)
                w.writerow([f"{stamp:%Y-%m-%d %H:%M:%S}", old, new, cause, names["videos"], names["crops"],
                            names["images_full"], sort_name])
        except OSError:
            log.exception("Copie de la correction %s impossible", stem)


def forget(stem: str) -> None:
    """« Annuler » dans Verifier : la correction n'en etait pas une."""
    if not stem:
        return
    with _lock:   # attend la fin de la copie en cours
        for sub in FOLDERS:
            for f in (ROOT / sub).glob(f"{stem}.*"):
                f.unlink(missing_ok=True)
        csv_path = ROOT / CSV_NAME
        try:
            with open(csv_path, encoding="utf-8-sig") as f:
                rows = list(csv.reader(f, delimiter=";"))
        except OSError:
            return
        keep = [r for r in rows if not any(c.startswith(stem) for c in r[4:7])]
        if len(keep) != len(rows):
            with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
                csv.writer(f, delimiter=";").writerows(keep)


def count() -> int:
    """Corrections recoltees (lignes du CSV)."""
    try:
        with open(ROOT / CSV_NAME, encoding="utf-8-sig") as f:
            return max(0, sum(1 for _ in f) - 1)
    except OSError:
        return 0
