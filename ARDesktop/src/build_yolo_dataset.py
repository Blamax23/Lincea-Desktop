#!/usr/bin/env python3
"""Pre-tri d'un dataset d'annotation YOLO a partir d'un run en mode diagnostic.

Lit le dossier de sortie d'un run (qui contient `_DEBUG/` et `_SANS_RESULTAT/`)
et produit un dossier `a_annoter/` DEDUPE et EQUILIBRE, pret pour Roboflow :

    a_annoter/
        positifs/         # frames ou YOLO a detecte qqch (numero OU panneau/sponsor)
                          # -> dedupees : 2-4 par passage au lieu de 30
        positifs_rates/   # frames echantillonnees des vidéos _SANS_RESULTAT
                          # (voiture presente mais YOLO l'a ratee) -> positifs durs
        MANIFEST.csv      # provenance + indices pour t'aider a annoter

Workflow d'annotation dans Roboflow
-----------------------------------
- Tu traces UNIQUEMENT la boite du VRAI numero de course.
- Tout ce que tu ne boxes pas (panneaux de signalisation, logos sponsors type
  IGOL) devient un NEGATIF implicite -> YOLO apprend a ne plus les detecter.
- Les images marquees `verifier_faux_positif` dans le MANIFEST sont celles ou le
  moteur s'est trompe (a priori un panneau/sponsor) : a annoter en priorite.

Aucune dependance lourde : stdlib + ffmpeg/ffprobe (deja requis par l'app).
Pas besoin d'opencv.

Exemples
--------
    # Apercu des volumes sans rien copier :
    python build_yolo_dataset.py /chemin/vers/Test/Test --dry-run

    # Generation reelle :
    python build_yolo_dataset.py /chemin/vers/Test/Test --out a_annoter \
        --per-passage 3 --sans-resultat-frames 6 --max-positifs 1800
"""
import argparse
import csv
import json
import re
import shutil
import subprocess
from pathlib import Path

FULL_RE = re.compile(r"^f(\d{5})_FULL\.jpg$")
VALID_NUMBER_RE = re.compile(r"^\d{1,3}[A-Z]?$")
VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".wmv", ".mpg", ".mpeg", ".mts", ".m2ts", ".ts"}


# ── Lecture des frames debug ────────────────────────────────────────────────
def list_full_frames(dbg_dir: Path):
    """[(frame_index, Path), ...] trie par numero de frame."""
    out = []
    for f in dbg_dir.glob("f*_FULL.jpg"):
        m = FULL_RE.match(f.name)
        if m:
            out.append((int(m.group(1)), f))
    return sorted(out)


def load_analyse(dbg_dir: Path):
    jp = dbg_dir / "analyse.json"
    if not jp.is_file():
        return None
    try:
        return json.load(open(jp, encoding="utf-8"))
    except Exception:
        return None


def passage_ranges(data):
    """[(frame_min, frame_max), ...] par passage, depuis analyse.json."""
    ranges = []
    for p in (data or {}).get("passages", []):
        frames = [c["frame_index"] for c in p.get("candidates", []) if "frame_index" in c]
        if frames:
            ranges.append((min(frames), max(frames)))
    return ranges


def winner_of(data):
    winners = []
    for p in (data or {}).get("passages", []):
        w = p.get("winner")
        if w and w.get("text"):
            winners.append(w["text"])
    return winners


def pick_evenly(items, k):
    """Choisit k elements repartis uniformement (debut..fin)."""
    if k <= 0 or not items:
        return []
    if len(items) <= k:
        return list(items)
    step = (len(items) - 1) / (k - 1)
    return [items[round(i * step)] for i in range(k)]


# ── Echantillonnage des vidéos ratees (via ffmpeg) ──────────────────────────
def ffprobe_duration(path: Path) -> float:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True)
        return float(out.stdout.strip())
    except Exception:
        return 0.0


def ffmpeg_grab(path: Path, t: float, out_jpg: Path) -> bool:
    cmd = ["ffmpeg", "-y", "-ss", f"{t:.3f}", "-i", str(path),
           "-frames:v", "1", "-q:v", "2", str(out_jpg)]
    return subprocess.run(cmd, capture_output=True).returncode == 0 and out_jpg.exists()


# ── Pipeline principal ──────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(description="Pre-tri dataset YOLO depuis un run _DEBUG.")
    ap.add_argument("run_dir", help="Dossier de sortie du run (contient _DEBUG/ et _SANS_RESULTAT/)")
    ap.add_argument("--out", default="a_annoter", help="Dossier de sortie (defaut: a_annoter)")
    ap.add_argument("--per-passage", type=int, default=3,
                    help="Frames gardees par passage (defaut: 3)")
    ap.add_argument("--sans-resultat-frames", type=int, default=6,
                    help="Frames echantillonnees par vidéo _SANS_RESULTAT (defaut: 6)")
    ap.add_argument("--max-positifs", type=int, default=1800,
                    help="Plafond global de frames positives (defaut: 1800)")
    ap.add_argument("--dry-run", action="store_true", help="Compte sans rien copier")
    args = ap.parse_args()

    run_dir = Path(args.run_dir).expanduser().resolve()
    dbg_root = run_dir / "_DEBUG"
    sans_dir = run_dir / "_SANS_RESULTAT"
    out_dir = (run_dir / args.out) if not Path(args.out).is_absolute() else Path(args.out)
    pos_dir = out_dir / "positifs"
    rates_dir = out_dir / "positifs_rates"

    if not dbg_root.is_dir():
        raise SystemExit(f"Dossier _DEBUG introuvable : {dbg_root}\n"
                         "As-tu bien lance le run en MODE DIAGNOSTIC ?")

    # 1) Positifs : dedup des frames debug (2-4 par passage)
    positifs = []  # (src_path, video, frame_index, winner, suspect)
    for dbg in sorted(p for p in dbg_root.iterdir() if p.is_dir()):
        fulls = list_full_frames(dbg)
        if not fulls:
            continue
        data = load_analyse(dbg)
        ranges = passage_ranges(data) or [(fulls[0][0], fulls[-1][0])]
        winners = winner_of(data)
        # Suspect = aucun gagnant, ou un gagnant au format douteux (lettres -> panneau/sponsor)
        suspect = (not winners) or any(not VALID_NUMBER_RE.match(w) for w in winners)
        chosen = []
        for a, b in ranges:
            seg = [(n, f) for (n, f) in fulls if a <= n <= b]
            chosen += pick_evenly(seg, args.per_passage)
        wtxt = "+".join(winners) if winners else ""
        for n, f in chosen:
            positifs.append((f, dbg.name, n, wtxt, suspect))

    # Plafond global : on garde en priorite les suspects (faux positifs a corriger),
    # puis on echantillonne uniformement le reste.
    if len(positifs) > args.max_positifs:
        suspects = [p for p in positifs if p[4]]
        normals = [p for p in positifs if not p[4]]
        keep_normals = max(0, args.max_positifs - len(suspects))
        positifs = suspects[:args.max_positifs] + pick_evenly(normals, keep_normals)

    # 2) Positifs durs : vidéos ou YOLO n'a RIEN vu (voiture pourtant presente)
    rates = []  # (video_path, n_frames)
    if sans_dir.is_dir():
        for vid in sorted(sans_dir.iterdir()):
            if vid.suffix.lower() in VIDEO_EXTS:
                rates.append(vid)

    n_pos = len(positifs)
    n_suspect = sum(1 for p in positifs if p[4])
    n_rates = len(rates) * args.sans_resultat_frames

    print(f"Run                : {run_dir}")
    print(f"Vidéos debug        : {len(list(dbg_root.iterdir()))}")
    print(f"POSITIFS retenus    : {n_pos}  (dont {n_suspect} suspects faux-positifs panneau/sponsor)")
    print(f"POSITIFS RATES      : ~{n_rates}  ({len(rates)} vidéos _SANS_RESULTAT x {args.sans_resultat_frames})")
    print(f"TOTAL a annoter     : ~{n_pos + n_rates}")
    print(f"Sortie              : {out_dir}")

    if args.dry_run:
        print("\n[dry-run] rien n'a ete copie.")
        return

    pos_dir.mkdir(parents=True, exist_ok=True)
    rates_dir.mkdir(parents=True, exist_ok=True)
    manifest = []

    for src, video, n, wtxt, suspect in positifs:
        dst_name = f"{video}__f{n:05d}.jpg"
        shutil.copy2(src, pos_dir / dst_name)
        manifest.append([dst_name, "positif", video, wtxt,
                         "verifier_faux_positif" if suspect else ""])

    if rates and shutil.which("ffmpeg"):
        for vid in rates:
            dur = ffprobe_duration(vid)
            if dur <= 0:
                dur = 10.0  # repli si ffprobe indisponible
            k = args.sans_resultat_frames
            for i in range(k):
                t = dur * (i + 0.5) / k
                dst_name = f"{vid.stem}__t{int(t*1000):07d}.jpg"
                if ffmpeg_grab(vid, t, rates_dir / dst_name):
                    manifest.append([dst_name, "positif_rate", vid.name, "", "voiture_ratee_par_yolo"])
    elif rates:
        print("ffmpeg introuvable : positifs_rates ignores.")

    with open(out_dir / "MANIFEST.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["fichier", "type", "source", "lecture_moteur", "indice_annotation"])
        w.writerows(manifest)

    print(f"\nOK : {len(manifest)} images ecrites dans {out_dir}")
    print(f"  - {pos_dir}")
    print(f"  - {rates_dir}")
    print(f"  - MANIFEST.csv (colonne 'indice_annotation' = quoi regarder)")
    print("\nImporte le dossier dans Roboflow et boxe UNIQUEMENT le vrai numero de course.")


if __name__ == "__main__":
    main()
