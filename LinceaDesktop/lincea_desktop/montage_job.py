"""Page Monter, cote Python : clips d'un dossier de numero, sortie par
defaut, lancement du montage automatique (classifier/src/montage.py).

Moteur : montage_engine.py (meme rendu que classifier/src/montage.py, mais
fenetres reprises du tri, detection allegee et encodage materiel). Chaque
clip est coupe au passage de la voiture, le premier garde son debut sous la
carte de presentation, puis tout est assemble.
"""
import os
import shutil
import sys
from pathlib import Path

from app_common import CACHE_DIR, MODELS_DIR
from rallye_common import VIDEO_EXTENSIONS, natural_key

from .sort_job import Job

MONTAGES_FOLDER = "_MONTAGES"   # meme nom que montage.MONTAGES_FOLDER (non importe : lourd)


def resolve_model():
    """Modele de detection pour reperer le passage : meme choix que l'app
    actuelle (premier modele apex/rallye par ordre alphabetique)."""
    models = sorted(MODELS_DIR.glob("*.pt"))
    for pref in ("apex", "rallye"):
        for m in models:
            if pref in m.stem.lower():
                return m
    return models[0] if models else None


# Modele generique (COCO : voiture, bus, camion) du suivi de la voiture. Dans
# un dossier a part : le dossier des modeles du tri liste tout ce qu'il contient.
CAR_MODEL_NAME = "car.pt"
CAR_MODEL_DIRS = [Path(__file__).resolve().parent.parent / "assets" / "car"]
if getattr(sys, "frozen", False):
    CAR_MODEL_DIRS.insert(0, Path(getattr(sys, "_MEIPASS", ".")) / "car")


def resolve_car_model():
    """Modele de detection des voitures, ou None s'il n'est pas installe
    (LINCEA_CAR_MODEL=<fichier .pt> pour en forcer un)."""
    forced = os.environ.get("LINCEA_CAR_MODEL", "").strip()
    if forced:
        return Path(forced) if Path(forced).is_file() else None
    return next((d / CAR_MODEL_NAME for d in CAR_MODEL_DIRS if (d / CAR_MODEL_NAME).is_file()), None)


def _car_model(car_cut: bool):
    """Modele voiture si l'option est demandee ; erreur claire s'il manque
    (pas de repli silencieux : l'utilisateur croirait avoir la nouvelle coupe)."""
    if not car_cut:
        return None
    model = resolve_car_model()
    if model is None:
        raise ValueError("Le modèle de détection des voitures n'est pas installé : "
                         "désactive « Suivre la voiture » ou réinstalle l'application.")
    return model


def list_clips(folder: str) -> list:
    """Videos du dossier (pas les sous-dossiers), dans l'ordre naturel des noms.
    Duree lue par ffprobe (cv2 echoue sur les chemins accentues sous Windows)."""
    from .montage_engine import probe
    root = Path(folder or "")
    if not root.is_dir():
        raise ValueError("Dossier introuvable.")
    clips = [p for p in root.iterdir()
             if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS and not p.name.startswith((".", "_"))]
    return [{"path": str(p), "name": p.name, "duration": round(probe(p).get("duration") or 0.0, 2)}
            for p in sorted(clips, key=lambda p: natural_key(p.name))]


def numbers_of(output_dir: str) -> list:
    """Dossiers de numero d'une sortie de tri qui contiennent des videos."""
    root = Path(output_dir or "")
    if not root.is_dir():
        return []
    out = []
    for d in sorted(root.iterdir(), key=lambda d: natural_key(d.name)):
        if not d.is_dir() or d.name.startswith("_"):
            continue
        n = sum(1 for p in d.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS)
        if n:
            out.append({"name": d.name, "path": str(d), "count": n})
    return out


def default_output(folder: str) -> str:
    """<sortie>/_MONTAGES/<numero>.mp4 pour un dossier de numero d'une sortie
    de tri ; sinon montage_<dossier>.mp4 a cote du dossier."""
    f = Path(folder)
    if (f.parent / "_PROGRESS.json").exists() or (f.parent / "_RECAP.csv").exists():
        return str(f.parent / MONTAGES_FOLDER / f"{f.name}.mp4")
    return str(f.parent / f"montage_{f.name}.mp4")


def import_logo(path: str) -> dict:
    src = Path(path)
    dest = CACHE_DIR / ("logo" + src.suffix.lower())
    shutil.copy(src, dest)
    return {"path": str(dest), "name": src.name, "preview": logo_preview(str(dest))}


def logo_preview(path: str):
    """Petite image du logo (data URL) pour l'apercu de la carte, ou None.
    Seuls les logos importes (dans le cache de l'app) sont lus."""
    p = Path(path or "")
    if not p.is_file() or p.parent.resolve() != CACHE_DIR.resolve() or not p.stem == "logo":
        return None
    try:
        import base64
        import io
        from PIL import Image
        img = Image.open(p).convert("RGBA")
        img.thumbnail((400, 160))
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


def _num(v, default):
    try:
        return max(0.0, float(str(v).replace(",", ".")))
    except (TypeError, ValueError):
        return default


def _cut(c):
    """Coupe reglee a la main pour un clip ({"start", "end", "arrival"}), ou None."""
    if not isinstance(c, dict):
        return None
    try:
        start, end = float(c["start"]), float(c["end"])
    except (KeyError, TypeError, ValueError):
        return None
    if not 0 <= start < end:
        return None
    cut = {"start": start, "end": end}
    if isinstance(c.get("arrival"), (int, float)):
        cut["arrival"] = float(c["arrival"])
    return cut


def start_montage(clips: list, metadata: dict, out_path: str, margin_before, margin_after,
                  intro_max, mode: str = "rapide", cuts: list = None, car_cut: bool = False) -> Job:
    """cuts : None (coupes automatiques) ou, pour chaque clip, sa coupe
    reglee a la main ({"start", "end", "arrival"})."""
    if not clips:
        raise ValueError("Aucun clip à monter.")
    missing = [c for c in clips if not Path(c).is_file()]
    if missing:
        raise ValueError(f"Clip introuvable : {Path(missing[0]).name}")
    if not out_path:
        raise ValueError("Choisis où enregistrer le montage.")
    model = resolve_model()
    if model is None:
        raise ValueError("Aucun modèle de détection installé.")
    car_model = _car_model(car_cut)
    out = Path(out_path)
    if out.suffix.lower() != ".mp4":
        out = out.with_suffix(".mp4")
    job = Job("montage")
    job.output_dir = str(out)
    items = [{"path": c} for c in clips]
    for item, cut in zip(items, cuts or []):
        if _cut(cut):
            item.update(_cut(cut))
    job.context.update({"mode": mode, "videos": len(clips), "model": model.name,
                        "margin_before": str(margin_before), "margin_after": str(margin_after),
                        "intro_max": str(intro_max), "coupes_main": sum("start" in i for i in items),
                        "logo": bool(metadata.get("logo")), "suivi_voiture": car_model is not None})
    meta = {k: str(metadata.get(k) or "").strip()
            for k in ("rallye", "date", "pilote", "copilote", "monteur", "logo", "numero")}

    def target():
        from .montage_engine import build_auto_montage   # YOLO charge seulement si besoin
        out.parent.mkdir(parents=True, exist_ok=True)
        extra = {"car_model_path": str(car_model)} if car_model is not None else {}
        build_auto_montage(items, meta, str(out), model_path=str(model),
                           margin_before=_num(margin_before, 2.0), margin_after=_num(margin_after, 2.0),
                           intro_max=_num(intro_max, 7.0), on_event=job.emit, stop_event=job.stop_event,
                           mode="compact" if mode == "compact" else "rapide", **extra)

    job._run(target)
    return job


def plan_windows(clips: list, margin_before, margin_after, intro_max, car_cut: bool = False) -> list:
    """Coupe automatique de chaque clip (page Monter, coupes a la main)."""
    model = resolve_model()
    if model is None:
        raise ValueError("Aucun modèle de détection installé.")
    car_model = _car_model(car_cut)
    from .montage_engine import plan_windows as plan
    extra = {"car_model_path": str(car_model)} if car_model is not None else {}
    return plan(clips, str(model), _num(margin_before, 2.0), _num(margin_after, 2.0), _num(intro_max, 7.0), **extra)
