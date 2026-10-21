"""Banc d'essai : juger une version du moteur sur un jeu de test FIGE.

    python bench.py verite   <sortie_corrigee> [-o verite.csv]
    python bench.py evaluer  <sortie> --verite verite.csv [--details details.csv]
    python bench.py comparer <sortie_A> <sortie_B> --verite verite.csv
    python bench.py rapide   <dossier_videos> <dossier_rapide> --verite verite.csv [-n 20]
    python bench.py montage  <mesures.json> [<mesures_B.json>]

Deroulement :
  1. Tri du jeu de test avec l'app (dossier de sortie VIDE, « Reprendre »
     decoche, « Deplacer » decoche, review IA decochee).
  2. Correction COMPLETE dans Verifier : plus rien dans _A_VERIFIER, les
     fichiers sans voiture dans _SANS_RESULTAT.
  3. `verite` lit le dossier corrige et ecrit verite.csv (une ligne par
     voiture). A relire : colonne `alerte`, voitures oubliees dans une video
     copiee entiere, instants d'entree/sortie a remplir sur 30-50 videos.
  4. Chaque nouvelle version : nouveau tri dans un dossier VIDE, puis
     `evaluer` / `comparer`.

La sortie du moteur est lue dans _MESURES.json (ecrit par engine.py, avec les
temps par etape), sinon dans _PROGRESS.json. Les corrections faites dans
Verifier ne modifient ni l'un ni l'autre.

Stdlib uniquement : se lance sans YOLO/Paddle.
"""
import argparse
import csv
import json
import math
import os
import random
import re
import shutil
import statistics
import sys
from pathlib import Path

from rallye_common import MEDIA_EXTENSIONS, is_sidecar_image, is_valid_number

# Memes noms qu'engine.py (pas importe : il charge cv2, YOLO et Paddle).
DOUBT_FOLDER = "_A_VERIFIER"
NO_RESULT_FOLDER = "_SANS_RESULTAT"
ILLEGIBLE_FOLDER = "_ILLISIBLE"
PROGRESS_FILE = "_PROGRESS.json"
MEASURES_FILE = "_MESURES.json"

NONE = "aucun"      # video/photo sans voiture
UNKNOWN = "?"       # a completer a la main
TRUTH_HEADER = ["fichier", "numero", "entree_s", "sortie_s", "alerte", "remarque"]

# Du meilleur au pire : sert a dire si une video s'ameliore ou se degrade.
VERDICTS = ["juste", "a_verifier", "oubli", "erreur"]
VERDICT_LABEL = {
    "juste": "juste sans intervention",
    "a_verifier": "envoyée à vérifier",
    "oubli": "voiture manquée sans alerte",
    "erreur": "ERREUR SILENCIEUSE",
}


# ── Lecture des resultats du moteur ──────────────────────────────────────────
def load_run(output_dir):
    """{fichier: {"statut", "passages", "temps_s"?, "etapes_s"?, ...}} + sessions."""
    out = Path(output_dir)
    mp = out / MEASURES_FILE
    if mp.is_file():
        data = json.loads(mp.read_text(encoding="utf-8"))
        return data.get("medias") or {}, data.get("sessions") or []
    pp = out / PROGRESS_FILE
    if pp.is_file():
        done = json.loads(pp.read_text(encoding="utf-8"))
        return ({rel: {"statut": r.get("status"), "passages": r.get("passages") or [],
                       "temps_s": r.get("elapsed_seconds")} for rel, r in done.items()}, [])
    raise SystemExit(f"Ni {MEASURES_FILE} ni {PROGRESS_FILE} dans {out} : est-ce bien "
                     f"un dossier de sortie du tri ?")


def _numbers(entry):
    """(fiables, a_verifier, illisible) predits pour un media."""
    reliable, doubt, illegible = set(), set(), False
    for p in entry.get("passages") or []:
        n = p.get("number")
        if not n:
            illegible = True
        elif p.get("reliable"):
            reliable.add(n)
        else:
            doubt.add(n)
    return reliable, doubt - reliable, illegible


# ── Verite : depuis le dossier corrige ───────────────────────────────────────
def _label(rel_parts):
    """Etiquette d'un fichier d'apres son emplacement dans la sortie corrigee :
    (numero, alerte)."""
    if len(rel_parts) == 2 and not rel_parts[0].startswith("_"):
        return rel_parts[0], ""
    if len(rel_parts) == 2 and rel_parts[0] == NO_RESULT_FOLDER:
        return NONE, ""
    if len(rel_parts) == 3 and rel_parts[0] == DOUBT_FOLDER and rel_parts[1] != ILLEGIBLE_FOLDER:
        return rel_parts[1], "encore dans _A_VERIFIER (non vérifié)"
    if rel_parts[:2] == (DOUBT_FOLDER, ILLEGIBLE_FOLDER):
        return UNKNOWN, "encore dans _ILLISIBLE : indiquer le numéro"
    return UNKNOWN, "emplacement inattendu : " + "/".join(rel_parts)


def _index_output(out):
    """nom de fichier -> [chemins relatifs (tuple)] des medias de la sortie."""
    index = {}
    for path in out.rglob("*"):
        rel = path.relative_to(out).parts
        if (not path.is_file() or path.name.startswith(".")
                or path.suffix.lower() not in MEDIA_EXTENSIONS or is_sidecar_image(path)
                or rel[0] in ("_MONTAGES", "_DEBUG")):
            continue
        index.setdefault(path.name, []).append(rel)
    return index


def _dedupe_variants(name):
    """Noms possibles apres dedupe_dest_path : C0001.MP4 -> C0001_2.MP4, ..."""
    stem, ext = os.path.splitext(name)
    return re.compile(re.escape(stem) + r"_\d+" + re.escape(ext) + "$")


def build_truth(output_dir):
    """Lignes de verite (dicts) + avertissements, depuis une sortie corrigee."""
    out = Path(output_dir)
    medias, _sessions = load_run(out)
    index = _index_output(out)
    claimed = set()
    rows, warnings = [], []

    def find(name):
        hits = [r for r in index.get(name, []) if r not in claimed]
        if not hits:
            pat = _dedupe_variants(name)
            hits = [r for n, rs in index.items() if pat.match(n) for r in rs if r not in claimed]
        return hits[0] if len(hits) == 1 else (None if not hits else "ambigu")

    for rel in sorted(medias):
        entry = medias[rel]
        names = [Path(p["clip"]).name for p in entry.get("passages") or [] if p.get("clip")]
        if not names:  # sans resultat : le media lui-meme, dans _SANS_RESULTAT
            names = [Path(rel).name]
        labels = []
        for name in dict.fromkeys(names):
            hit = find(name)
            if hit == "ambigu":
                labels.append((UNKNOWN, f"plusieurs fichiers {name} : rattacher à la main"))
            elif hit is None:
                labels.append((NONE, f"{name} supprimé pendant la vérification : "
                                     f"confirmer qu'il n'y a pas de voiture"))
            else:
                claimed.add(hit)
                labels.append(_label(hit))
        cars = [lab for lab in labels if lab[0] != NONE]
        kept = cars or labels[:1]
        seen = set()
        for number, alert in kept:
            if number in seen:
                continue
            seen.add(number)
            if number not in (NONE, UNKNOWN) and not is_valid_number(number):
                alert = (alert + " ; " if alert else "") + "numéro au format inattendu"
            rows.append({"fichier": rel, "numero": number, "entree_s": "", "sortie_s": "",
                         "alerte": alert, "remarque": ""})

    leftovers = sorted("/".join(r) for rs in index.values() for r in rs if r not in claimed)
    if leftovers:
        warnings.append(f"{len(leftovers)} fichier(s) de la sortie ne correspondent à aucune "
                        f"vidéo triée (ajoutés à la main ?) : " + ", ".join(leftovers[:10])
                        + (" …" if len(leftovers) > 10 else ""))
    return rows, warnings


def write_truth(rows, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=TRUTH_HEADER, delimiter=";")
        w.writeheader()
        w.writerows(rows)


def _float(v):
    v = (v or "").strip().replace(",", ".")
    return float(v) if v else None


def load_truth(path):
    """{fichier: [{"numero", "entree_s", "sortie_s"}]}  (numero en majuscules)."""
    raw = Path(path).read_text(encoding="utf-8-sig")
    first = raw.splitlines()[0] if raw else ""
    delim = ";" if ";" in first or "," not in first else ","
    truth = {}
    for i, row in enumerate(csv.DictReader(raw.splitlines(), delimiter=delim), start=2):
        rel = (row.get("fichier") or "").strip()
        if not rel:
            continue
        number = (row.get("numero") or "").strip().upper()
        number = NONE if number in ("", NONE.upper()) else number
        try:
            start, end = _float(row.get("entree_s")), _float(row.get("sortie_s"))
        except ValueError:
            raise SystemExit(f"{path} ligne {i} : entree_s / sortie_s doit être un nombre de secondes")
        truth.setdefault(rel, []).append({"numero": number, "entree_s": start, "sortie_s": end,
                                          "alerte": (row.get("alerte") or "").strip()})
    return truth


# ── Evaluation ───────────────────────────────────────────────────────────────
def _match_keys(truth, medias):
    """fichier de verite -> cle dans les resultats (meme chemin, sinon meme nom
    de fichier s'il est unique des deux cotes)."""
    by_name = {}
    for rel in medias:
        by_name.setdefault(Path(rel).name, []).append(rel)
    truth_names = {}
    for rel in truth:
        truth_names.setdefault(Path(rel).name, []).append(rel)
    keys = {}
    for rel in truth:
        if rel in medias:
            keys[rel] = rel
        else:
            cands = by_name.get(Path(rel).name, [])
            if len(cands) == 1 and len(truth_names[Path(rel).name]) == 1:
                keys[rel] = cands[0]
    return keys


def judge(truth_rows, entry):
    """Verdict d'un media + detail des voitures."""
    expected = {r["numero"] for r in truth_rows} - {NONE}
    reliable, doubt, illegible = _numbers(entry)
    wrong_silent = reliable - expected
    wrong_flagged = doubt - expected
    cars = {}
    for n in expected:
        cars[n] = ("auto" if n in reliable else "a_verifier" if n in doubt
                   else "illisible" if illegible else "manque")
    flagged = bool(doubt or illegible)
    if wrong_silent:
        verdict = "erreur"
    elif any(v == "manque" for v in cars.values()) and not flagged:
        verdict = "oubli"
    elif flagged or any(v != "auto" for v in cars.values()):
        verdict = "a_verifier"
    else:
        verdict = "juste"
    return {"verdict": verdict, "voitures": cars, "erreurs": sorted(wrong_silent),
            "fausses_pistes": sorted(wrong_flagged), "fiables": sorted(reliable),
            "douteux": sorted(doubt), "illisible": illegible}


def upper_bound_95(k, n):
    """Borne haute (95 %) d'un taux observe k/n (Wilson ; k=0 -> ~3/n)."""
    if n == 0:
        return float("nan")
    z = 1.96
    p = k / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return min(1.0, (centre + spread) / (1 + z * z / n))


def _timing_errors(truth_rows, entry, margin):
    """Pour les voitures avec entree/sortie connues : ecarts debut/fin du
    passage predit (meme numero) et couverture par le clip [debut-marge ; fin+marge]."""
    out = []
    passages = entry.get("passages") or []
    for r in truth_rows:
        if r["numero"] == NONE or r["entree_s"] is None or r["sortie_s"] is None:
            continue
        same = [p for p in passages if p.get("number") == r["numero"]
                and p.get("start_sec") is not None]
        if not same:
            out.append({"trouve": False})
            continue

        def overlap(p):
            return min(p["end_sec"], r["sortie_s"]) - max(p["start_sec"], r["entree_s"])
        p = max(same, key=overlap)
        out.append({"trouve": True,
                    "ecart_debut": p["start_sec"] - r["entree_s"],
                    "ecart_fin": p["end_sec"] - r["sortie_s"],
                    "couvert": (p["start_sec"] - margin <= r["entree_s"]
                                and p["end_sec"] + margin >= r["sortie_s"])})
    return out


def _last_params(sessions):
    return (sessions[-1].get("parametres") or {}) if sessions else {}


def evaluate(output_dir, truth):
    medias, sessions = load_run(output_dir)
    keys = _match_keys(truth, medias)
    margin = float(_last_params(sessions).get("video_margin_seconds", 5.0) or 0.0)
    per_media, timing, unknown = {}, [], []
    for rel, rows in sorted(truth.items()):
        key = keys.get(rel)
        if key is None:
            continue
        if any(r["numero"] == UNKNOWN for r in rows):
            unknown.append(rel)
            continue
        entry = medias[key]
        res = judge(rows, entry)
        res["temps_s"] = entry.get("temps_s")
        res["entry"] = entry
        per_media[rel] = res
        timing += _timing_errors(rows, entry, margin)

    n = len(per_media)
    count = {v: sum(1 for r in per_media.values() if r["verdict"] == v) for v in VERDICTS}
    cars = [s for r in per_media.values() for s in r["voitures"].values()]
    silent = sum(len(r["erreurs"]) for r in per_media.values())
    flagged_wrong = sum(len(r["fausses_pistes"]) for r in per_media.values())
    pred_passages = sum(len(r["entry"].get("passages") or []) for r in per_media.values())
    true_cars = len(cars)

    # Temps : seulement les medias mesures (temps_s present).
    timed = [r["entry"] for r in per_media.values() if r["entry"].get("temps_s") is not None]
    stages, counts = {}, {}
    for e in timed:
        for k, v in (e.get("etapes_s") or {}).items():
            stages[k] = stages.get(k, 0.0) + v
        for k, v in (e.get("compteurs") or {}).items():
            counts[k] = counts.get(k, 0) + v
    total_time = sum(e["temps_s"] for e in timed)
    if stages:
        stages["autre"] = max(0.0, total_time - sum(stages.values()))
    video_s = sum(e.get("duree_video_s") or 0.0 for e in timed)
    load_s = sum(sum((s.get("chargement") or {}).get("etapes_s", {}).values()) for s in sessions)
    found = [t for t in timing if t["trouve"]]

    return {
        "dossier": str(output_dir),
        "medias": n,
        "absents": sorted(set(truth) - set(keys)),
        "a_completer": unknown,
        "verdicts": count,
        "voitures": true_cars,
        "voitures_auto": cars.count("auto"),
        "voitures_a_verifier": cars.count("a_verifier"),
        "voitures_perdues": cars.count("manque") + cars.count("illisible"),
        "erreurs_silencieuses": silent,
        "erreurs_silencieuses_borne95": upper_bound_95(count["erreur"], n),
        "fausses_pistes": flagged_wrong,
        "passages_predits": pred_passages,
        "temps_total_s": total_time,
        "temps_median_s": statistics.median([e["temps_s"] for e in timed]) if timed else None,
        "duree_video_s": video_s,
        "chargement_s": load_s,
        "etapes_s": stages,
        "compteurs": counts,
        "coupes": {
            "voitures_avec_instants": len(timing),
            "passage_trouve": len(found),
            "ecart_debut_median_s": (statistics.median(abs(t["ecart_debut"]) for t in found)
                                     if found else None),
            "ecart_fin_median_s": (statistics.median(abs(t["ecart_fin"]) for t in found)
                                   if found else None),
            "couvertes": sum(1 for t in found if t["couvert"]),
            "marge_s": margin,
        },
        "sessions": sessions,
        "detail": per_media,
    }


# ── Affichage ────────────────────────────────────────────────────────────────
def pct(k, n):
    return "—" if not n else f"{k / n * 100:.1f} %".replace(".", ",")


def _secs(s):
    if s is None:
        return "—"
    s = float(s)
    if s >= 3600:
        return f"{int(s // 3600)} h {int(s % 3600 // 60):02d}"
    if s >= 60:
        return f"{int(s // 60)} min {int(s % 60):02d} s"
    return f"{s:.1f} s".replace(".", ",")


def _metric_rows(m):
    """[(libelle, valeur_affichee, valeur_numerique, plus_haut_est_mieux)]"""
    n, v, cars = m["medias"], m["verdicts"], m["voitures"]
    rows = [
        ("Fichiers évalués", str(n), n, None),
        ("Justes sans intervention", f"{v['juste']} ({pct(v['juste'], n)})",
         v["juste"] / n if n else 0, True),
        ("Envoyés à vérifier", f"{v['a_verifier']} ({pct(v['a_verifier'], n)})",
         v["a_verifier"] / n if n else 0, False),
        ("Voitures manquées sans alerte", str(v["oubli"]), v["oubli"], False),
        ("ERREURS SILENCIEUSES (fichiers)", f"{v['erreur']} (max "
         f"{pct(m['erreurs_silencieuses_borne95'], 1)} à 95 %)", v["erreur"], False),
        ("Mauvais numéros classés fiables", str(m["erreurs_silencieuses"]),
         m["erreurs_silencieuses"], False),
        ("Voitures : bon numéro fiable", f"{m['voitures_auto']}/{cars} ({pct(m['voitures_auto'], cars)})",
         m["voitures_auto"] / cars if cars else 0, True),
        ("Voitures : bon numéro à vérifier", str(m["voitures_a_verifier"]), m["voitures_a_verifier"], None),
        ("Voitures perdues (illisible/manquée)", str(m["voitures_perdues"]), m["voitures_perdues"], False),
        ("Mauvais numéros signalés douteux", str(m["fausses_pistes"]), m["fausses_pistes"], False),
        ("Passages produits / voitures", f"{m['passages_predits']} / {cars}", m["passages_predits"], None),
    ]
    c = m["coupes"]
    if c["voitures_avec_instants"]:
        rows += [
            ("Coupes : passage retrouvé", f"{c['passage_trouve']}/{c['voitures_avec_instants']}",
             c["passage_trouve"], True),
            ("Coupes : voiture entière dans le clip",
             f"{c['couvertes']}/{c['passage_trouve']} (marge {c['marge_s']:g} s)",
             c["couvertes"] / c["passage_trouve"] if c["passage_trouve"] else 0, True),
            ("Coupes : écart médian entrée", _secs(c["ecart_debut_median_s"]),
             c["ecart_debut_median_s"] or 0, False),
            ("Coupes : écart médian sortie", _secs(c["ecart_fin_median_s"]),
             c["ecart_fin_median_s"] or 0, False),
        ]
    if m["temps_total_s"]:
        per_min = m["temps_total_s"] / (m["duree_video_s"] / 60) if m["duree_video_s"] else None
        rows += [
            ("Temps de tri (hors chargement)", _secs(m["temps_total_s"]), m["temps_total_s"], False),
            ("Temps médian par fichier", _secs(m["temps_median_s"]), m["temps_median_s"], False),
            ("Calcul par minute de vidéo", _secs(per_min), per_min or 0, False),
            ("Chargement des modèles", _secs(m["chargement_s"]), m["chargement_s"], False),
        ]
    return rows


def print_report(m):
    s = m["sessions"][-1] if m["sessions"] else {}
    print(f"\n== {m['dossier']}")
    env = s.get("environnement") or {}
    if s:
        print(f"   {s.get('debut', '')} · {env.get('machine', '')} {env.get('systeme', '')}"
              f" · commit {env.get('commit', '?')} · YOLO {s.get('modele_yolo', '?')}"
              f" ({s.get('execution_yolo', '?')})")
    for label, shown, _v, _b in _metric_rows(m):
        print(f"   {label:<40} {shown}")
    if m["etapes_s"]:
        total = sum(m["etapes_s"].values())
        print("\n   Temps par étape :")
        for k, v in sorted(m["etapes_s"].items(), key=lambda kv: kv[1], reverse=True):
            print(f"     {k:<20} {_secs(v):>14}  {pct(v, total):>8}")
        c = m["compteurs"]
        print("\n   Compteurs :")
        for k in sorted(c):
            print(f"     {k:<24} {c[k]:>12,}".replace(",", " "))
    _print_warnings(m)


def _print_warnings(m):
    if m["absents"]:
        print(f"\n   {len(m['absents'])} fichier(s) de la vérité absents de ce tri "
              f"(normal pour le sous-ensemble rapide).")
    if m["a_completer"]:
        print(f"   {len(m['a_completer'])} fichier(s) ignoré(s) : numéro « ? » à compléter "
              f"dans la vérité.")
    worst = [(rel, r) for rel, r in m["detail"].items() if r["verdict"] in ("erreur", "oubli")]
    if worst:
        print("\n   À regarder :")
        for rel, r in worst[:30]:
            print(f"     {VERDICT_LABEL[r['verdict']]:<28} {rel}  vérité={_truth_str(r)} "
                  f"fiables={','.join(r['fiables']) or '-'} douteux={','.join(r['douteux']) or '-'}")


def _truth_str(r):
    return ",".join(sorted(r["voitures"])) or NONE


def write_details(m, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["fichier", "verdict", "verite", "fiables", "douteux", "illisible", "temps_s"])
        for rel, r in m["detail"].items():
            w.writerow([rel, r["verdict"], _truth_str(r), ",".join(r["fiables"]),
                        ",".join(r["douteux"]), "oui" if r["illisible"] else "",
                        r.get("temps_s") or ""])


def compare(dir_a, dir_b, truth):
    """Evalue A et B sur les SEULS fichiers presents dans les deux tris."""
    a, b = evaluate(dir_a, truth), evaluate(dir_b, truth)
    common = set(a["detail"]) & set(b["detail"])
    if len(common) != a["medias"] or len(common) != b["medias"]:
        print(f"\nAttention : les deux tris ne portent pas sur les mêmes fichiers "
              f"({a['medias']} / {b['medias']}, {len(common)} en commun). Seuls les "
              f"fichiers communs sont comparés.")
        sub = {rel: rows for rel, rows in truth.items() if rel in common}
        a, b = evaluate(dir_a, sub), evaluate(dir_b, sub)
    return a, b


def print_comparison(a, b):
    common = sorted(set(a["detail"]) & set(b["detail"]))
    print(f"\n{'':<40} {'A':>26} {'B':>26}   évolution")
    for (label, sa, va, better), (_l, sb, vb, _b) in zip(_metric_rows(a), _metric_rows(b)):
        trend = ""
        if better is not None and isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            if abs(vb - va) > 1e-9:
                good = (vb > va) == better
                trend = "mieux" if good else "MOINS BIEN"
                if label.startswith("Temps") or label.startswith("Calcul"):
                    trend += f" ({(vb / va - 1) * 100:+.0f} %)" if va else ""
        print(f"{label:<40} {sa:>26} {sb:>26}   {trend}")

    if a["etapes_s"] and b["etapes_s"]:
        print("\nTemps par étape (A → B) :")
        for k in sorted(set(a["etapes_s"]) | set(b["etapes_s"]),
                        key=lambda k: -a["etapes_s"].get(k, 0.0)):
            ta, tb = a["etapes_s"].get(k, 0.0), b["etapes_s"].get(k, 0.0)
            ev = f"{(tb / ta - 1) * 100:+.0f} %" if ta else "nouveau"
            print(f"  {k:<20} {_secs(ta):>14} → {_secs(tb):>14}   {ev}")

    pa, pb = _last_params(a["sessions"]), _last_params(b["sessions"])
    diff = {k for k in set(pa) | set(pb) if pa.get(k) != pb.get(k) and k != "resume"}
    if diff:
        print("\nRéglages différents entre A et B (le résultat en dépend) :")
        for k in sorted(diff):
            print(f"  {k}: {pa.get(k)} → {pb.get(k)}")
    ea = (a["sessions"][-1].get("environnement") or {}) if a["sessions"] else {}
    eb = (b["sessions"][-1].get("environnement") or {}) if b["sessions"] else {}
    if ea.get("machine") != eb.get("machine") or ea.get("systeme") != eb.get("systeme"):
        print("\nAttention : machines différentes, les temps ne sont pas comparables.")

    changed = [(rel, a["detail"][rel], b["detail"][rel]) for rel in common
               if a["detail"][rel]["verdict"] != b["detail"][rel]["verdict"]
               or a["detail"][rel]["fiables"] != b["detail"][rel]["fiables"]]
    worse = [c for c in changed if VERDICTS.index(c[2]["verdict"]) > VERDICTS.index(c[1]["verdict"])]
    better = [c for c in changed if VERDICTS.index(c[2]["verdict"]) < VERDICTS.index(c[1]["verdict"])]
    other = [c for c in changed if c not in worse and c not in better]
    for title, items in (("Dégradés", worse), ("Améliorés", better), ("Autres changements", other)):
        if items:
            print(f"\n{title} ({len(items)}) :")
            for rel, ra, rb in items[:40]:
                print(f"  {rel}  vérité={_truth_str(ra)}  "
                      f"A: {VERDICT_LABEL[ra['verdict']]} [{','.join(ra['fiables']) or '-'}]  →  "
                      f"B: {VERDICT_LABEL[rb['verdict']]} [{','.join(rb['fiables']) or '-'}]")
    if not changed:
        print("\nAucun fichier n'a changé de résultat.")


# ── Sous-ensemble rapide ─────────────────────────────────────────────────────
def pick_quick_subset(truth, n, seed=1):
    """~n fichiers : d'abord les cas difficiles (plusieurs voitures, aucune
    voiture, remarques), completes au hasard (graine fixe = toujours les memes)."""
    rng = random.Random(seed)
    files = sorted(truth)
    hard = [f for f in files if len({r["numero"] for r in truth[f]}) > 1
            or any(r["numero"] == NONE for r in truth[f])]
    rng.shuffle(hard)
    chosen = hard[: n // 2]
    rest = [f for f in files if f not in chosen]
    rng.shuffle(rest)
    chosen += rest[: n - len(chosen)]
    return sorted(chosen)


def copy_subset(files, src_dir, dst_dir):
    src, dst = Path(src_dir), Path(dst_dir)
    copied = 0
    for rel in files:
        s, d = src / rel, dst / rel
        if not s.is_file():
            print(f"  introuvable : {s}")
            continue
        d.parent.mkdir(parents=True, exist_ok=True)
        if d.exists():
            continue
        try:
            os.link(s, d)          # lien physique : instantane, aucun espace disque
        except OSError:
            shutil.copy2(s, d)
        copied += 1
    return copied


# ── Montage ──────────────────────────────────────────────────────────────────
def print_montage(paths):
    data = [json.loads(Path(p).read_text(encoding="utf-8")) for p in paths]
    names = sorted({k for d in data for k in d.get("etapes_s", {})},
                   key=lambda k: -data[0].get("etapes_s", {}).get(k, 0.0))
    print(f"{'':<22}" + "".join(f"{Path(p).stem[:24]:>26}" for p in paths))
    print(f"{'total':<22}" + "".join(f"{_secs(d['duree_s']):>26}" for d in data))
    print(f"{'clips':<22}" + "".join(f"{d.get('clips', 0):>26}" for d in data))
    for k in names:
        print(f"{k:<22}" + "".join(f"{_secs(d.get('etapes_s', {}).get(k, 0.0)):>26}" for d in data))
    for k in sorted({k for d in data for k in d.get("compteurs", {})}):
        print(f"{k:<22}" + "".join(f"{d.get('compteurs', {}).get(k, 0):>26}" for d in data))


# ── Ligne de commande ────────────────────────────────────────────────────────
def main(argv=None):
    ap = argparse.ArgumentParser(description="Banc d'essai du tri (voir le haut de bench.py).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("verite", help="écrire verite.csv depuis une sortie corrigée")
    p.add_argument("sortie")
    p.add_argument("-o", "--out", default="verite.csv")
    p = sub.add_parser("evaluer", help="noter un tri par rapport à la vérité")
    p.add_argument("sortie")
    p.add_argument("--verite", required=True)
    p.add_argument("--details", help="CSV du verdict par fichier")
    p.add_argument("--json", help="métriques au format JSON")
    p = sub.add_parser("comparer", help="comparer deux tris (A = référence)")
    p.add_argument("sortie_a")
    p.add_argument("sortie_b")
    p.add_argument("--verite", required=True)
    p = sub.add_parser("rapide", help="créer le sous-ensemble rapide (~20 fichiers)")
    p.add_argument("videos", help="dossier d'entrée du jeu complet")
    p.add_argument("destination")
    p.add_argument("--verite", required=True)
    p.add_argument("-n", type=int, default=20)
    p = sub.add_parser("montage", help="temps par étape d'un ou plusieurs montages")
    p.add_argument("mesures", nargs="+")
    args = ap.parse_args(argv)

    if args.cmd == "verite":
        if Path(args.out).exists():
            raise SystemExit(f"{args.out} existe déjà : choisis un autre nom (-o) pour ne pas "
                             f"écraser une vérité relue à la main.")
        rows, warnings = build_truth(args.sortie)
        write_truth(rows, args.out)
        files = {r["fichier"] for r in rows}
        alerts = [r for r in rows if r["alerte"]]
        print(f"{args.out} : {len(files)} fichiers, "
              f"{sum(1 for r in rows if r['numero'] not in (NONE, UNKNOWN))} voitures, "
              f"{sum(1 for r in rows if r['numero'] == NONE)} sans voiture.")
        if alerts:
            print(f"{len(alerts)} ligne(s) avec une alerte à traiter (colonne « alerte ») :")
            for r in alerts[:20]:
                print(f"  {r['fichier']} [{r['numero']}] {r['alerte']}")
        for w in warnings:
            print("Attention : " + w)
        print("À faire : relire, ajouter une ligne par voiture oubliée dans une vidéo, "
              "et remplir entree_s / sortie_s sur 30 à 50 voitures.")
    elif args.cmd == "evaluer":
        m = evaluate(args.sortie, load_truth(args.verite))
        print_report(m)
        if args.details:
            write_details(m, args.details)
            print(f"\nDétail par fichier : {args.details}")
        if args.json:
            slim = {k: v for k, v in m.items() if k != "detail"}
            Path(args.json).write_text(json.dumps(slim, ensure_ascii=False, indent=1, default=str),
                                       encoding="utf-8")
    elif args.cmd == "comparer":
        print(f"A = {args.sortie_a}\nB = {args.sortie_b}")
        print_comparison(*compare(args.sortie_a, args.sortie_b, load_truth(args.verite)))
    elif args.cmd == "rapide":
        files = pick_quick_subset(load_truth(args.verite), args.n)
        copied = copy_subset(files, args.videos, args.destination)
        print(f"{copied} fichier(s) placés dans {args.destination} ({len(files)} choisis).")
    elif args.cmd == "montage":
        print_montage(args.mesures)
    return 0


if __name__ == "__main__":
    sys.exit(main())
