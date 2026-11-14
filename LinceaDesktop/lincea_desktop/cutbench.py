"""Mesure de la qualite de la coupe du montage (edition libre).

Pour savoir si « Suivre la voiture » coupe mieux que la seule lecture du
numero, il faut une reference : l'instant ou la voiture apparait et celui
ou elle disparait, notes A LA MAIN sur un echantillon de clips. Ce module :

1. choisit l'echantillon (pick_clips) : clips d'un dossier trie, jour et nuit,
   repartis entre les numeros ;
2. memorise les notes (load, mark) dans ~/Lincea_benchmarks/coupes/ : le
   dossier trie n'est jamais modifie ;
3. compare chaque methode a ces notes (evaluate) : fenetre du numero seul,
   puis elargie a la voiture par chaque modele « voiture » donne.

Une methode se juge sur ce que le spectateur voit du film final (marges du
montage comprises) : voiture coupee a l'entree ou a la sortie, et secondes de
plan vide en trop.
"""
import csv
import hashlib
import json
import random
import statistics
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from fftools import FFMPEG
from log_setup import get_logger
from rallye_common import VIDEO_EXTENSIONS

from . import montage_engine as me

log = get_logger("desktop")

ROOT = Path.home() / "Lincea_benchmarks" / "coupes"
SAMPLE = 40            # clips a noter
NIGHT_LUMA = 50        # luminosite moyenne (0-255) sous laquelle un clip est « de nuit »
NIGHT_SHARE = 0.4      # part de clips de nuit dans l'echantillon
MARGIN = 2.0           # marges du montage par defaut (avant et apres)
CUT_TOLERANCE = 0.2    # s : au-dela, la voiture est coupee (manquee a l'ecran)
_NO_WINDOW = {"creationflags": 0x08000000} if sys.platform == "win32" else {}


class CutError(Exception):
    """Message destine a l'utilisateur."""


# ── Stockage ─────────────────────────────────────────────────────────────────
def set_dir(folder) -> Path:
    folder = Path(folder).resolve()
    key = hashlib.sha1(str(folder).encode("utf-8")).hexdigest()[:8]
    return ROOT / f"{folder.name}-{key}"


def _read(path: Path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def _safe_clip(folder, rel) -> Path:
    """Chemin du clip, a l'interieur du dossier seulement."""
    root = Path(folder).resolve()
    path = (root / str(rel)).resolve()
    if root not in path.parents or not path.is_file():
        raise CutError("Clip introuvable dans ce dossier.")
    return path


# ── Echantillon ──────────────────────────────────────────────────────────────
def luminosity(path, duration: float = 0.0):
    """Luminosite moyenne (0-255) d'une image prise au milieu du clip, ou None."""
    cmd = [FFMPEG, "-v", "error", "-nostdin", "-ss", f"{max(0.0, duration * 0.4):.2f}", "-i", str(path),
           "-frames:v", "1", "-vf", "scale=32:18:flags=area,format=gray", "-f", "rawvideo", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=30, **_NO_WINDOW).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return sum(out) / len(out) if out else None


def candidates(folder, stats: dict = None) -> list:
    """Clips d'un dossier trie dont la fenetre vient du tri (un seul passage) :
    [{"rel", "number", "duration", "luma"}]. `stats` (optionnel) recoit
    {"videos": n, "unreadable": n} pour expliquer un echantillon vide."""
    root = Path(folder)
    out = []
    stats = stats if stats is not None else {}
    stats.update(videos=0, unreadable=0)
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name.startswith("_"):
            continue
        for p in sorted(d.iterdir()):
            if not p.is_file() or p.suffix.lower() not in VIDEO_EXTENSIONS or p.name.startswith((".", "_")):
                continue
            stats["videos"] += 1
            info = me.probe(p)
            if not info or not info["duration"]:
                stats["unreadable"] += 1   # vide (0 octet, espace libere) ou abimee
                continue
            if me.sort_window(p, info["duration"]) is None:
                continue
            out.append({"rel": f"{d.name}/{p.name}", "number": d.name, "duration": round(info["duration"], 2),
                        "luma": luminosity(p, info["duration"])})
    return out


def pick(cands: list, n: int = SAMPLE, seed: int = 1) -> list:
    """`n` clips : NIGHT_SHARE de nuit, le reste de jour, le plus de numeros
    differents possible (un clip par numero avant d'en reprendre)."""
    rnd = random.Random(seed)

    def spread(items, k, avoid=()):
        by_number = {}
        for c in items:
            by_number.setdefault(c["number"], []).append(c)
        for lst in by_number.values():
            rnd.shuffle(lst)
        numbers = list(by_number)
        rnd.shuffle(numbers)
        numbers.sort(key=lambda num: num in avoid)   # d'abord les numeros pas encore choisis
        chosen = []
        while len(chosen) < k and any(by_number.values()):
            for num in numbers:
                if by_number[num] and len(chosen) < k:
                    chosen.append(by_number[num].pop())
        return chosen

    night = [c for c in cands if c["luma"] is not None and c["luma"] < NIGHT_LUMA]
    day = [c for c in cands if c not in night]
    picked = spread(night, round(n * NIGHT_SHARE))
    picked += spread(day, n - len(picked), avoid={c["number"] for c in picked})
    if len(picked) < n:   # pas assez de jour (ou de nuit) : on complete avec le reste
        rest = [c for c in cands if c not in picked]
        picked += spread(rest, n - len(picked))
    rnd.shuffle(picked)
    return picked


def start_set(folder, n: int = SAMPLE) -> dict:
    """Choisit l'echantillon d'un dossier (ou le recharge s'il existe deja)."""
    existing = load(folder)
    if existing["clips"]:
        return existing
    stats = {}
    cands = candidates(folder, stats)
    if len(cands) < 5:
        if stats["videos"] and stats["unreadable"] > stats["videos"] / 2:
            raise CutError(f"{stats['unreadable']} vidéos sur {stats['videos']} sont vides ou illisibles dans ce dossier "
                           "(espace libéré ?). Ouvre le dossier dont les vidéos sont encore là.")
        raise CutError("Pas assez de clips avec une fenêtre issue du tri (un seul passage par vidéo, "
                       "dossier de sortie complet avec son _PROGRESS.json) dans ce dossier.")
    clips = [{"rel": c["rel"], "duration": c["duration"], "night": bool(c["luma"] is not None and c["luma"] < NIGHT_LUMA)}
             for c in pick(cands, min(n, len(cands)))]
    _write(set_dir(folder) / "selection.json", {"folder": str(Path(folder).resolve()),
                                                "created": datetime.now().isoformat(timespec="seconds"),
                                                "clips": clips})
    return load(folder)


def load(folder) -> dict:
    """{"clips": [{"rel", "duration", "night", "arrival", "leave", "skip", "tilt",
    "engine"}], "noted": n}. `tilt` (la camera se baisse brusquement) et `engine`
    (le moteur n'est plus audible) sont facultatifs : ils ne comptent pas dans « note »."""
    d = set_dir(folder)
    sel = _read(d / "selection.json", {})
    marks = _read(d / "notes.json", {})
    clips = []
    for c in sel.get("clips", []):
        m = marks.get(c["rel"], {}) if isinstance(marks.get(c["rel"]), dict) else {}
        clips.append({**c, "arrival": m.get("arrival"), "leave": m.get("leave"), "skip": bool(m.get("skip")),
                      "tilt": m.get("tilt"), "engine": m.get("engine")})
    noted = sum(1 for c in clips if c["skip"] or (c["arrival"] is not None and c["leave"] is not None))
    return {"clips": clips, "noted": noted, "dir": str(d)}


def mark(folder, rel, arrival=None, leave=None, skip=False, tilt=None, engine=None) -> dict:
    """Memorise les instants (secondes) d'un clip de l'echantillon."""
    d = set_dir(folder)
    if rel not in {c["rel"] for c in _read(d / "selection.json", {}).get("clips", [])}:
        raise CutError("Ce clip ne fait pas partie de l'échantillon.")
    duration = next(c["duration"] for c in _read(d / "selection.json", {})["clips"] if c["rel"] == rel)

    def clean(v):
        if v is None or v == "":
            return None
        try:
            return round(min(max(float(v), 0.0), duration), 2)
        except (TypeError, ValueError):
            raise CutError("Instant invalide.")

    a, l = clean(arrival), clean(leave)
    t, e = clean(tilt), clean(engine)
    if a is not None and l is not None and l < a:
        raise CutError("La sortie de la voiture ne peut pas précéder son entrée.")
    marks = _read(d / "notes.json", {})
    marks[rel] = {"arrival": a, "leave": l, "skip": bool(skip), "tilt": t, "engine": e}
    _write(d / "notes.json", marks)
    return load(folder)


# ── Mesure ───────────────────────────────────────────────────────────────────
def _cut(arrival, leave, duration):
    """Coupe du montage (marges par defaut) pour une fenetre de passage."""
    return max(0.0, arrival - MARGIN), min(duration, leave + MARGIN)


def judge(truth, window, duration) -> dict:
    """Ce que voit le spectateur avec `window` (arrivee, sortie) quand la vraie
    presence de la voiture est `truth`."""
    start, end = _cut(window[0], window[1], duration)
    return {"cut_in": max(0.0, start - truth[0]), "cut_out": max(0.0, truth[1] - end),
            "empty": max(0.0, truth[0] - start) + max(0.0, end - truth[1]),
            "err_in": window[0] - truth[0], "err_out": window[1] - truth[1]}


def _summary(rows: list) -> dict:
    n = len(rows)
    if not n:
        return {"clips": 0}
    return {"clips": n,
            "cut_in": sum(1 for r in rows if r["cut_in"] > CUT_TOLERANCE),
            "cut_out": sum(1 for r in rows if r["cut_out"] > CUT_TOLERANCE),
            "perfect": sum(1 for r in rows if r["cut_in"] <= CUT_TOLERANCE and r["cut_out"] <= CUT_TOLERANCE),
            "empty_mean": round(statistics.mean(r["empty"] for r in rows), 2),
            "err_median": round(statistics.median(abs(x) for r in rows for x in (r["err_in"], r["err_out"])), 2)}


def evaluate(folder, car_models: dict) -> dict:
    """Compare chaque methode aux notes. `car_models` : {nom: chemin du modele
    voiture}. Methodes : « numero » (fenetre du tri) puis une par modele."""
    data = load(folder)
    todo = [c for c in data["clips"] if not c["skip"] and c["arrival"] is not None and c["leave"] is not None]
    if not todo:
        raise CutError("Note d'abord quelques clips (entrée et sortie de la voiture).")
    methods = ["numero", *car_models]
    loaded = {}
    rows = {m: [] for m in methods}
    details = []
    for c in todo:
        path = _safe_clip(folder, c["rel"])
        info = me.probe(path)
        win = me.sort_window(path, info.get("duration")) if info else None
        if win is None:
            continue
        truth = (c["arrival"], c["leave"])
        line = {"clip": c["rel"], "nuit": c["night"], "verite": f"{truth[0]:.2f}-{truth[1]:.2f}"}
        for m in methods:
            if m == "numero":
                w = win
            else:
                if m not in loaded:
                    from ultralytics import YOLO
                    loaded[m] = YOLO(str(car_models[m]))
                w = me.car_extent(path, info, loaded[m], win[0], win[1])
            j = judge(truth, w, info["duration"])
            j["night"] = c["night"]
            rows[m].append(j)
            line[m] = f"{w[0]:.2f}-{w[1]:.2f}"
            line[f"{m}_coupe"] = f"entree {j['cut_in']:.1f}s / sortie {j['cut_out']:.1f}s"
        details.append(line)
    report = {"methods": methods, "evaluated": len(details), "noted": len(todo),
              "all": {m: _summary(rows[m]) for m in methods},
              "night": {m: _summary([r for r in rows[m] if r["night"]]) for m in methods},
              "day": {m: _summary([r for r in rows[m] if not r["night"]]) for m in methods}}
    out = set_dir(folder) / f"mesure-{datetime.now():%Y%m%d-%H%M%S}"
    out.mkdir(parents=True, exist_ok=True)
    _write(out / "mesure.json", report)
    if details:
        with open(out / "details.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(details[0]), delimiter=";")
            w.writeheader()
            w.writerows(details)
    return {**report, "page": str(out)}
