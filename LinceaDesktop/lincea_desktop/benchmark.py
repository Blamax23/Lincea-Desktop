"""Banc d'essai de Verifier (edition libre seulement) : juger un modele.

Principe, en trois temps :
1. On trie un jeu de videos avec le modele de REFERENCE, puis on le corrige
   COMPLETEMENT dans Verifier : ce dossier corrige devient la verite
   (`_BANC/verite.csv`, une ligne par voiture).
2. On trie les MEMES videos avec un autre modele, dans un dossier VIDE.
3. On compare : pour chaque modele, combien de fichiers sont justes sans
   intervention, envoyes a verifier, oublies ou faux sans alerte (erreur
   silencieuse), les coupes, les temps par etape. Le compte rendu est une page
   HTML et un tableau CSV, ranges dans ~/Lincea_benchmarks/.

Le calcul est celui de classifier/src/bench.py (meme jugement que la ligne de
commande `python bench.py comparer`), utilise tel quel sans le modifier.
"""
import csv
import html
import json
import re
from datetime import datetime
from pathlib import Path

import bench
from log_setup import get_logger

from .verify import DOUBT as DOUBT_DIR
from .verify import Verifier, VerifyError

log = get_logger("desktop")

REPORTS_ROOT = Path.home() / "Lincea_benchmarks"
BENCH_DIR = "_BANC"
TRUTH_NAME = "verite.csv"
CAUSES_NAME = "causes.json"         # cause (lecture / detection) de chaque correction faite dans Verifier
CAUSES = ("lecture", "detection")
NO_CAR = "aucune voiture"
LIST_LIMIT = 60          # fichiers listes par rubrique dans le compte rendu (le CSV a tout)


class BenchError(Exception):
    """Message affichable tel quel."""


def _guard(fn, *args):
    """bench.py quitte avec SystemExit (message) sur un dossier qui n'est pas un tri."""
    try:
        return fn(*args)
    except SystemExit as exc:
        raise BenchError(str(exc)) from None
    except (OSError, ValueError, KeyError) as exc:
        log.exception("Banc d'essai : lecture impossible")
        raise BenchError(f"Fichiers de mesures illisibles : {exc}") from exc


def _model_name(sessions) -> str:
    name = (sessions[-1].get("modele_yolo") if sessions else "") or ""
    return re.sub(r"(_openvino_model|\.pt|\.onnx|\.mlpackage)$", "", name)


# ── Causes des corrections (cases « lecture / detection » de Verifier) ───────
def _number_of(rel: str) -> str:
    """Numero que portait le fichier d'apres son dossier dans la sortie de tri."""
    parts = Path(rel).parts
    if not parts:
        return ""
    if parts[0] == DOUBT_DIR:
        return "illisible" if len(parts) > 1 and parts[1] == bench.ILLEGIBLE_FOLDER else (parts[1] if len(parts) > 2 else "")
    if parts[0] == bench.NO_RESULT_FOLDER:
        return NO_CAR
    return parts[0] if len(parts) > 1 else ""


def _load_causes(root) -> dict:
    try:
        data = json.loads((Path(root) / BENCH_DIR / CAUSES_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_causes(root, data: dict) -> None:
    path = Path(root) / BENCH_DIR / CAUSES_NAME
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def record_cause(root, old_rel: str, new_rel: str, new_folder: str, cause: str) -> None:
    """Note la cause d'une correction (appelee quand un fichier change de dossier dans
    Verifier). Une confirmation (meme numero) n'est pas une erreur : rien n'est note.
    Voiture inexistante ou ratee = toujours une erreur de detection."""
    old = _number_of(old_rel)
    new = NO_CAR if new_folder == bench.NO_RESULT_FOLDER else new_folder
    if not new or old.casefold() == new.casefold():
        return
    cause = "detection" if NO_CAR in (old, new) else (cause if cause in CAUSES else "lecture")
    data = _load_causes(root)
    data[Path(new_rel).name] = {"cause": cause, "de": old, "vers": new}
    _save_causes(root, data)


def forget_cause(root, rel: str) -> None:
    """« Annuler » dans Verifier : la correction n'a plus de cause."""
    data = _load_causes(root)
    if data.pop(Path(rel).name, None) is not None:
        _save_causes(root, data)


# ── 1. Verite ────────────────────────────────────────────────────────────────
def truth_path(folder) -> Path:
    return Path(folder) / BENCH_DIR / TRUTH_NAME


def make_truth(folder) -> dict:
    """Ecrit la verite depuis le dossier CORRIGE et renvoie un resume."""
    folder = Path(folder)
    rows, warnings = _guard(bench.build_truth, folder)
    if not rows:
        raise BenchError("Ce dossier ne contient aucun fichier trié : est-ce bien le dossier de sortie d'un tri ?")
    path = truth_path(folder)
    path.parent.mkdir(exist_ok=True)
    _guard(bench.write_truth, rows, path)
    try:
        tree = Verifier(folder).tree()
        todo = (tree["doubt"] or {}).get("total", 0)
    except VerifyError:
        todo = 0
    cars = [r for r in rows if r["numero"] not in (bench.NONE, bench.UNKNOWN)]
    alerts = [r for r in rows if r["alerte"]]
    return {
        "path": str(path),
        "files": len({r["fichier"] for r in rows}),
        "cars": len(cars),
        "none": sum(1 for r in rows if r["numero"] == bench.NONE),
        "unknown": sum(1 for r in rows if r["numero"] == bench.UNKNOWN),
        "todo": todo,                                   # fichiers encore dans « À vérifier »
        "alerts_count": len(alerts),
        "alerts": [{"fichier": r["fichier"], "alerte": r["alerte"]} for r in alerts[:12]],
        "warnings": warnings,
    }


# ── 2. Un tri a comparer ─────────────────────────────────────────────────────
def describe_run(folder) -> dict:
    folder = Path(folder)
    medias, sessions = _guard(bench.load_run, folder)
    model = _model_name(sessions)
    return {"path": str(folder), "folder": folder.name, "model": model, "medias": len(medias),
            "label": model or folder.name}


# ── 3. Comparaison ───────────────────────────────────────────────────────────
def _trend(label, ra, rb):
    """('mieux' | 'moins bien' | '', ecart en % pour les temps)."""
    va, better, vb = ra[2], ra[3], rb[2]
    if better is None or not isinstance(va, (int, float)) or not isinstance(vb, (int, float)):
        return "", ""
    if abs(vb - va) <= 1e-9:
        return "", ""
    pct = f"{(vb / va - 1) * 100:+.0f} %" if va and label.startswith(("Temps", "Calcul")) else ""
    return ("better" if (vb > va) == better else "worse"), pct


def _unique_labels(labels):
    seen, out = {}, []
    for lab in labels:
        seen[lab] = seen.get(lab, 0) + 1
        out.append(lab if seen[lab] == 1 else f"{lab} ({seen[lab]})")
    return out


def _causes_by_media(ref_dir, run, common) -> dict:
    """fichier de la verite -> cause (« lecture », « detection » ou « mixte »), d'apres les
    corrections notees dans Verifier. Un clip deplace garde son nom (ou « nom_2 » si le
    dossier cible en avait un)."""
    causes = _load_causes(ref_dir)
    if not causes:
        return {}
    out = {}
    for rel in common:
        entry = run["detail"][rel]["entry"]
        names = [Path(p["clip"]).name for p in entry.get("passages") or [] if p.get("clip")] or [Path(rel).name]
        found = set()
        for name in dict.fromkeys(names):
            pattern = bench._dedupe_variants(name)
            found |= {c["cause"] for key, c in causes.items() if key == name or pattern.match(key)}
        if found:
            out[rel] = found.pop() if len(found) == 1 else "mixte"
    return out


def _guess_error_kind(detail) -> str:
    """Cause probable d'une erreur de modele d'apres ce qu'il a produit (pas de zone trouvee =
    detection ; zone illisible = lecture ; mauvais numero = ambigu : mauvaise lecture OU zone
    d'une autre voiture)."""
    states = set(detail["voitures"].values())
    if "manque" in states:
        return "detection"
    if "illisible" in states:
        return "lecture"
    return "ambigu"


def attribute_errors(ref_dir, runs, common, labels) -> dict:
    """Detection ou lecture ? Cause des erreurs de la reference (notee par l'utilisateur dans
    Verifier) et sort de ces fichiers chez chaque autre modele ; nouvelles erreurs de chaque
    modele classees d'apres ce qu'il a produit."""
    ref = runs[0]["detail"]
    by_media = _causes_by_media(ref_dir, runs[0], common)
    wrong = {rel for rel in common if ref[rel]["verdict"] in ("erreur", "oubli")}
    groups = {c: sorted(r for r, v in by_media.items() if v == c) for c in (*CAUSES, "mixte")}
    unknown = sorted(wrong - set(by_media))
    result = {
        "available": bool(by_media),
        "reference": {"lecture": len(groups["lecture"]), "detection": len(groups["detection"]),
                      "mixte": len(groups["mixte"]), "non_precisee": len(unknown)},
        "candidates": [],
    }
    for j in range(1, len(runs)):
        det = runs[j]["detail"]
        sort_out = {}
        for cause, rels in groups.items():
            sort_out[cause] = {"total": len(rels),
                               "justes": sum(1 for r in rels if det[r]["verdict"] == "juste"),
                               "a_verifier": sum(1 for r in rels if det[r]["verdict"] == "a_verifier"),
                               "faux": sum(1 for r in rels if det[r]["verdict"] in ("erreur", "oubli"))}
        new = [r for r in sorted(common) if ref[r]["verdict"] in ("juste", "a_verifier")
               and det[r]["verdict"] in ("erreur", "oubli")]
        kinds = {"detection": 0, "lecture": 0, "ambigu": 0}
        for r in new:
            kinds[_guess_error_kind(det[r])] += 1
        result["candidates"].append({"label": labels[j], "sort": sort_out, "new_total": len(new), "new": kinds})
    return result


def _ratio(k, n):
    return {"count": k, "total": n, "pct": round(k / n * 100, 1) if n else None}


def build_scores(runs) -> dict:
    """Pourcentages : un score global par tri, puis le detail (fichiers, voitures, coupes).

    `better` : True si plus haut = mieux, False si plus bas = mieux."""
    headline, detail = [], []

    def add(into, label, getter, better, hint=""):
        into.append({"label": label, "better": better, "hint": hint, "values": [getter(r) for r in runs]})

    add(headline, "Réussite globale", lambda r: _ratio(r["verdicts"]["juste"], r["medias"]), True,
        "fichiers justes sans que tu aies à intervenir")
    add(headline, "Fiabilité", lambda r: _ratio(r["verdicts"]["juste"] + r["verdicts"]["a_verifier"], r["medias"]), True,
        "fichiers justes ou signalés à vérifier : rien de faux n'est passé inaperçu")
    for label, key, better in (("Justes sans intervention", "juste", True),
                               ("Envoyés à vérifier", "a_verifier", False),
                               ("Erreurs silencieuses (mauvais numéro classé fiable)", "erreur", False),
                               ("Voitures manquées sans alerte", "oubli", False)):
        add(detail, f"Fichiers : {label.lower()}" if key != "erreur" else f"Fichiers : {label}",
            lambda r, key=key: _ratio(r["verdicts"][key], r["medias"]), better)
    add(detail, "Voitures : bon numéro, classé fiable", lambda r: _ratio(r["voitures_auto"], r["voitures"]), True)
    add(detail, "Voitures : bon numéro, à vérifier", lambda r: _ratio(r["voitures_a_verifier"], r["voitures"]), None)
    add(detail, "Voitures perdues (illisibles ou manquées)", lambda r: _ratio(r["voitures_perdues"], r["voitures"]), False)
    add(detail, "Passages produits en trop (mauvais numéros douteux)",
        lambda r: _ratio(r["fausses_pistes"], r["passages_predits"]), False)
    if all(r["coupes"]["voitures_avec_instants"] for r in runs):
        add(detail, "Coupes : passage retrouvé",
            lambda r: _ratio(r["coupes"]["passage_trouve"], r["coupes"]["voitures_avec_instants"]), True)
        add(detail, "Coupes : voiture entière dans le clip",
            lambda r: _ratio(r["coupes"]["couvertes"], r["coupes"]["passage_trouve"]), True)
    return {"headline": headline, "detail": detail}


def _points(row, j):
    """Ecart en points de pourcentage du tri j par rapport a la reference, et sa tendance."""
    a, b = row["values"][0]["pct"], row["values"][j]["pct"]
    if a is None or b is None:
        return "", ""
    d = round(b - a, 1)
    if not d or row["better"] is None:
        return (f"{d:+.1f}".replace(".", ",") + " pt" if d else "="), ""
    good = (d > 0) == bool(row["better"])
    return f"{d:+.1f}".replace(".", ",") + " pt", "better" if good else "worse"


def _fmt_pct(v):
    return "—" if v["pct"] is None else f"{v['pct']:.1f} %".replace(".", ",")


def build_report(ref_dir, candidate_dirs) -> dict:
    """Compare le tri de reference (dossier corrige = verite) a un ou plusieurs autres tris."""
    ref_dir = Path(ref_dir)
    candidate_dirs = [Path(d) for d in candidate_dirs]
    if not candidate_dirs:
        raise BenchError("Ajoute au moins un tri à comparer.")
    if not truth_path(ref_dir).is_file():
        make_truth(ref_dir)
    if any(d.resolve() == ref_dir.resolve() for d in candidate_dirs):
        raise BenchError("Le tri à comparer est le dossier de référence lui-même : choisis un autre dossier.")
    truth = _guard(bench.load_truth, truth_path(ref_dir))
    dirs = [ref_dir] + candidate_dirs

    runs = [_guard(bench.evaluate, d, truth) for d in dirs]
    notes = []
    common = set.intersection(*(set(r["detail"]) for r in runs))
    if not common:
        raise BenchError("Aucun fichier en commun entre ces tris et la vérité : "
                         "les tris doivent porter sur les mêmes vidéos.")
    if any(r["medias"] != len(common) for r in runs):
        notes.append(f"Les tris ne portent pas tous sur les mêmes fichiers : seuls les {len(common)} "
                     f"fichiers communs sont comparés.")
        sub = {rel: rows for rel, rows in truth.items() if rel in common}
        runs = [_guard(bench.evaluate, d, sub) for d in dirs]
    for r in runs:
        if r["a_completer"]:
            notes.append(f"{len(r['a_completer'])} fichier(s) de la vérité ont un numéro « ? » à compléter "
                         f"dans {TRUTH_NAME} : ils ne sont pas comptés.")
            break

    labels = _unique_labels([_model_name(r["sessions"]) or Path(d).name for r, d in zip(runs, dirs)])

    # Tableau : une ligne par critere, alignees par libelle d'un tri a l'autre.
    per_run = [{row[0]: row for row in bench._metric_rows(r)} for r in runs]
    order = []
    for table in per_run:
        for lab in table:
            if lab not in order:
                order.append(lab)
    table = []
    for lab in order:
        cells = []
        for j, rows in enumerate(per_run):
            row = rows.get(lab)
            if row is None:
                cells.append({"text": "—", "trend": "", "pct": ""})
                continue
            trend, pct = ("", "")
            if j > 0 and lab in per_run[0]:
                trend, pct = _trend(lab, per_run[0][lab], row)
            cells.append({"text": row[1], "trend": trend, "pct": pct})
        table.append({"label": lab, "cells": cells})

    stages = []
    keys = sorted(set().union(*(r["etapes_s"] for r in runs)), key=lambda k: -runs[0]["etapes_s"].get(k, 0.0))
    for k in keys:
        stages.append({"label": k, "values": [r["etapes_s"].get(k) for r in runs]})

    params = [bench._last_params(r["sessions"]) for r in runs]
    diff = {}
    for k in sorted(set().union(*params)):
        vals = [p.get(k) for p in params]
        if k != "resume" and any(v != vals[0] for v in vals):
            diff[k] = [str(v) for v in vals]
    envs = [(r["sessions"][-1].get("environnement") or {}) if r["sessions"] else {} for r in runs]
    if any(e.get("machine") != envs[0].get("machine") or e.get("systeme") != envs[0].get("systeme") for e in envs):
        notes.append("Les tris n'ont pas été faits sur la même machine : les temps ne sont pas comparables.")

    candidates = []
    for j in range(1, len(runs)):
        a, b = runs[0]["detail"], runs[j]["detail"]
        changed = [(rel, a[rel], b[rel]) for rel in sorted(common)
                   if a[rel]["verdict"] != b[rel]["verdict"] or a[rel]["fiables"] != b[rel]["fiables"]]
        rank = bench.VERDICTS.index
        buckets = {
            "degraded": [c for c in changed if rank(c[2]["verdict"]) > rank(c[1]["verdict"])],
            "improved": [c for c in changed if rank(c[2]["verdict"]) < rank(c[1]["verdict"])],
        }
        buckets["other"] = [c for c in changed if c not in buckets["degraded"] and c not in buckets["improved"]]

        def view(c):
            rel, ra, rb = c
            return {"fichier": rel, "verite": bench._truth_str(ra),
                    "ref": f"{bench.VERDICT_LABEL[ra['verdict']]} [{','.join(ra['fiables']) or '-'}]",
                    "cand": f"{bench.VERDICT_LABEL[rb['verdict']]} [{','.join(rb['fiables']) or '-'}]"}

        better = sum(1 for row in table if row["cells"][j]["trend"] == "better")
        worse = sum(1 for row in table if row["cells"][j]["trend"] == "worse")
        va, vb = runs[0]["verdicts"], runs[j]["verdicts"]
        ta, tb = runs[0]["temps_total_s"], runs[j]["temps_total_s"]
        candidates.append({
            "label": labels[j], "better": better, "worse": worse, "changed": len(changed),
            "silent_ref": va["erreur"], "silent_cand": vb["erreur"],
            "juste_ref": va["juste"], "juste_cand": vb["juste"],
            "time_pct": round((tb / ta - 1) * 100) if ta and tb else None,
            **{k: {"count": len(v), "items": [view(c) for c in v[:LIST_LIMIT]]} for k, v in buckets.items()},
        })

    return {
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "reference": labels[0], "labels": labels, "folders": [str(d) for d in dirs],
        "files": len(common), "scores": build_scores(runs), "table": table, "stages": stages, "params": diff, "notes": notes,
        "candidates": candidates, "causes": attribute_errors(ref_dir, runs, common, labels),
        "_runs": runs, "_common": sorted(common),
    }


def summary_lines(report) -> list:
    """Phrases de synthese, dans l'ordre d'importance (erreurs silencieuses d'abord)."""
    lines = []
    ref = report["reference"]
    for row in report["scores"]["headline"]:
        vals = "  ·  ".join(f"{lab} {_fmt_pct(v)}" for lab, v in zip(report["labels"], row["values"]))
        lines.append(f"{row['label']} : {vals}")
    for c in report["candidates"]:
        sa, sb = c["silent_ref"], c["silent_cand"]
        sil = ("autant d'erreurs silencieuses" if sa == sb else
               f"{'moins' if sb < sa else 'plus'} d'erreurs silencieuses ({sa} → {sb})")
        ju = ("autant de fichiers justes sans intervention" if c["juste_ref"] == c["juste_cand"] else
              f"{'plus' if c['juste_cand'] > c['juste_ref'] else 'moins'} de fichiers justes sans "
              f"intervention ({c['juste_ref']} → {c['juste_cand']})")
        t = ""
        if c["time_pct"] is not None:
            t = f" ; temps de tri {c['time_pct']:+d} %" if c["time_pct"] else " ; même temps de tri"
        lines.append(f"{c['label']} par rapport à {ref} : {sil}, {ju}{t}. "
                     f"{c['better']} critère(s) en progrès, {c['worse']} en recul.")
    lines += cause_lines(report)
    return lines


def cause_lines(report) -> list:
    """Detection ou lecture : phrases de synthese."""
    c = report["causes"]
    if not c["available"]:
        return ["Détection ou lecture : aucune cause notée dans Vérifier pour ce dossier (coche « lecture » ou "
                "« détection » à chaque correction)."]
    r = c["reference"]
    lines = [f"Erreurs de {report['reference']} corrigées par toi : {r['lecture']} de lecture, {r['detection']} de "
             f"détection" + (f", {r['mixte']} mixtes" if r["mixte"] else "") +
             (f", {r['non_precisee']} sans cause notée" if r["non_precisee"] else "") + "."]
    for cand in c["candidates"]:
        s = cand["sort"]
        lines.append(f"{cand['label']} : corrige {s['lecture']['justes']}/{s['lecture']['total']} erreurs de lecture "
                     f"et {s['detection']['justes']}/{s['detection']['total']} de détection ; "
                     f"{cand['new_total']} nouvelle(s) erreur(s) (détection {cand['new']['detection']}, "
                     f"lecture {cand['new']['lecture']}, ambiguës {cand['new']['ambigu']}).")
    return lines


# ── Compte rendu ─────────────────────────────────────────────────────────────
_CSS = """
:root{--ink:#1c1c1e;--mut:#6b6b70;--bg:#f4f4f2;--card:#fff;--line:#e2e2de;--ok:#1a7f4b;--bad:#c4372e;--acc:#2f5bff}
@media (prefers-color-scheme:dark){:root{--ink:#f1f1f2;--mut:#a0a0a8;--bg:#17171a;--card:#202024;--line:#33333a;--ok:#4cc38a;--bad:#ff7a70;--acc:#7b9bff}}
body{font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;color:var(--ink);background:var(--bg);margin:0;padding:32px 16px}
main{max-width:1000px;margin:0 auto}h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 10px}
.sub{color:var(--mut);margin:0 0 24px}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 20px;margin:0 0 12px}
table{border-collapse:collapse;width:100%;background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:hidden}
th,td{padding:8px 12px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}th{font-size:13px;color:var(--mut)}
tr:last-child td{border-bottom:0}td.n{white-space:nowrap}.better{color:var(--ok);font-weight:600}.worse{color:var(--bad);font-weight:600}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px}.note{color:var(--mut);font-size:14px}
ul{padding-left:20px}li{margin:4px 0}.tag{font-size:12px;color:var(--mut)}
.big{display:flex;gap:32px;flex-wrap:wrap;margin-top:8px}.pct{font-size:32px;font-weight:700}
"""


def render_html(report) -> str:
    e = html.escape
    labels = report["labels"]
    out = [f"<!doctype html><html lang='fr'><head><meta charset='utf-8'>"
           f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
           f"<title>Compte rendu du banc d'essai</title><style>{_CSS}</style></head><body><main>",
           "<h1>Compte rendu du banc d'essai</h1>",
           f"<p class='sub'>{e(report['date'])} · {report['files']} fichiers comparés · "
           f"référence : <b>{e(report['reference'])}</b></p>"]
    out.append("<div class='card'><b>En bref</b><ul>" +
               "".join(f"<li>{e(s)}</li>" for s in summary_lines(report)) + "</ul></div>")
    for n in report["notes"]:
        out.append(f"<div class='card note'>⚠️ {e(n)}</div>")

    out.append("<h2>Score global</h2><div class='scores'>")
    for row in report["scores"]["headline"]:
        out.append(f"<div class='card'><b>{e(row['label'])}</b><span class='note'> · {e(row['hint'])}</span>"
                   f"<div class='big'>")
        for j, (lab, v) in enumerate(zip(labels, row["values"])):
            gap = ""
            if j:
                txt, trend = _points(row, j)
                gap = f" <span class='{trend}'>{e(txt)}</span>" if txt else ""
            out.append(f"<div><span class='tag'>{e(lab)}{' (réf.)' if j == 0 else ''}</span><br>"
                       f"<span class='pct'>{e(_fmt_pct(v))}</span>{gap} "
                       f"<span class='tag'>{v['count']}/{v['total']}</span></div>")
        out.append("</div></div>")
    out.append("</div><h2>En détail (pourcentages)</h2><table><tr><th>Critère</th>" +
               "".join(f"<th>{e(lab)}{' (réf.)' if i == 0 else ''}</th>" for i, lab in enumerate(labels)) + "</tr>")
    for row in report["scores"]["detail"]:
        out.append(f"<tr><td>{e(row['label'])}</td>")
        for j, v in enumerate(row["values"]):
            txt, trend = _points(row, j) if j else ("", "")
            gap = f" <span class='{trend}'>{e(txt)}</span>" if txt and trend else ""
            out.append(f"<td class='n'>{e(_fmt_pct(v))} <span class='tag'>({v['count']}/{v['total']})</span>{gap}</td>")
        out.append("</tr>")
    out.append("</table>")

    out.append("<h2>Résultats (valeurs brutes)</h2><table><tr><th>Critère</th>" +
               "".join(f"<th>{e(lab)}{' (réf.)' if i == 0 else ''}</th>" for i, lab in enumerate(labels)) + "</tr>")
    for row in report["table"]:
        out.append(f"<tr><td>{e(row['label'])}</td>")
        for c in row["cells"]:
            tag = {"better": "mieux", "worse": "moins bien"}.get(c["trend"], "")
            extra = f" <span class='{c['trend']}'>{tag}{' ' + e(c['pct']) if c['pct'] else ''}</span>" if tag else ""
            out.append(f"<td class='n'>{e(c['text'])}{extra}</td>")
        out.append("</tr>")
    out.append("</table>")

    if report["stages"]:
        out.append("<h2>Temps par étape</h2><table><tr><th>Étape</th>" +
                   "".join(f"<th>{e(lab)}</th>" for lab in labels) + "</tr>")
        for s in report["stages"]:
            out.append(f"<tr><td>{e(s['label'])}</td>" +
                       "".join(f"<td class='n'>{bench._secs(v) if v is not None else '—'}</td>" for v in s["values"]) +
                       "</tr>")
        out.append("</table>")

    if report["params"]:
        out.append("<h2>Réglages différents</h2><p class='note'>Le résultat en dépend : à garder en tête.</p>"
                   "<table><tr><th>Réglage</th>" + "".join(f"<th>{e(lab)}</th>" for lab in labels) + "</tr>")
        for k, vals in report["params"].items():
            out.append(f"<tr><td class='mono'>{e(k)}</td>" + "".join(f"<td class='mono'>{e(v)}</td>" for v in vals) + "</tr>")
        out.append("</table>")

    causes = report["causes"]
    out.append("<h2>Détection ou lecture ?</h2>")
    if not causes["available"]:
        out.append("<p class='note'>Aucune cause notée dans Vérifier. À chaque correction, coche « lecture » "
                   "(le numéro a été mal lu) ou « détection » (la voiture ou la plaque a été mal trouvée) : "
                   "ce tableau montrera où chaque modèle se trompe.</p>")
    else:
        r = causes["reference"]
        out.append(f"<p class='note'>Erreurs de <b>{e(report['reference'])}</b> corrigées à la main : "
                   f"{r['lecture']} de lecture, {r['detection']} de détection, {r['mixte']} mixtes, "
                   f"{r['non_precisee']} sans cause notée.</p>")
        for cand in causes["candidates"]:
            out.append(f"<table><tr><th>{e(cand['label'])}</th><th>Fichiers</th><th>Maintenant justes</th>"
                       f"<th>À vérifier</th><th>Toujours faux</th></tr>")
            for key, name in (("lecture", "Erreurs de lecture de la référence"),
                              ("detection", "Erreurs de détection de la référence"), ("mixte", "Erreurs mixtes")):
                s = cand["sort"][key]
                if s["total"]:
                    out.append(f"<tr><td>{name}</td><td class='n'>{s['total']}</td><td class='n better'>{s['justes']}</td>"
                               f"<td class='n'>{s['a_verifier']}</td><td class='n worse'>{s['faux']}</td></tr>")
            n = cand["new"]
            out.append(f"<tr><td>Nouvelles erreurs (justes chez la référence) : détection probable / lecture probable / "
                       f"ambiguës</td><td class='n'>{cand['new_total']}</td><td class='n' colspan='3'>"
                       f"{n['detection']} / {n['lecture']} / {n['ambigu']}</td></tr></table>")
        out.append("<p class='note'>« Ambiguë » : mauvais numéro, qui vient soit d'une mauvaise lecture, soit d'un "
                   "recadrage sur la plaque d'une autre voiture. Seule ta case « lecture / détection » le dit.</p>")

    titles = (("degraded", "Fichiers dégradés"), ("improved", "Fichiers améliorés"), ("other", "Autres changements"))
    for c in report["candidates"]:
        out.append(f"<h2>{e(c['label'])} comparé à {e(report['reference'])}</h2>")
        for key, title in titles:
            b = c[key]
            if not b["count"]:
                continue
            out.append(f"<div class='card'><b>{title} ({b['count']})</b><ul>")
            for it in b["items"]:
                out.append(f"<li><span class='mono'>{e(it['fichier'])}</span> · vérité <b>{e(it['verite'])}</b><br>"
                           f"<span class='tag'>{e(report['reference'])} :</span> {e(it['ref'])} → "
                           f"<span class='tag'>{e(c['label'])} :</span> {e(it['cand'])}</li>")
            if b["count"] > len(b["items"]):
                out.append(f"<li class='note'>… et {b['count'] - len(b['items'])} autres (voir details.csv)</li>")
            out.append("</ul></div>")
        if not c["changed"]:
            out.append("<p class='note'>Aucun fichier n'a changé de résultat.</p>")
    out.append("<h2>Dossiers comparés</h2><ul>" + "".join(
        f"<li>{e(lab)} : <span class='mono'>{e(f)}</span></li>" for lab, f in zip(labels, report["folders"])) + "</ul>")
    out.append("</main></body></html>")
    return "".join(out)


def write_details(report, path):
    """Un fichier par ligne : la verite et le verdict de chaque tri (pour un tableur)."""
    runs, labels = report["_runs"], report["labels"]
    truth = _guard(bench.load_truth, truth_path(report["folders"][0]))
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        head = ["fichier", "verite"]
        for lab in labels:
            head += [f"{lab} : verdict", f"{lab} : numeros fiables", f"{lab} : numeros douteux"]
        w.writerow(head)
        for rel in report["_common"]:
            row = [rel, ",".join(sorted(r["numero"] for r in truth[rel])) or bench.NONE]
            for run in runs:
                d = run["detail"][rel]
                row += [bench.VERDICT_LABEL[d["verdict"]], ",".join(d["fiables"]), ",".join(d["douteux"])]
            w.writerow(row)


def save_report(report) -> dict:
    """Ecrit compte-rendu.html + details.csv dans ~/Lincea_benchmarks/<date>_<reference>/."""
    slug = re.sub(r"[^\w.-]+", "-", report["reference"]).strip("-") or "tri"
    folder = REPORTS_ROOT / f"{datetime.now():%Y-%m-%d_%Hh%M}_{slug}"
    folder.mkdir(parents=True, exist_ok=True)
    page = folder / "compte-rendu.html"
    page.write_text(render_html(report), encoding="utf-8")
    write_details(report, folder / "details.csv")
    return {"folder": str(folder), "page": str(page)}


def public(report) -> dict:
    """Partie du rapport envoyee a l'interface (sans les structures internes)."""
    return {k: v for k, v in report.items() if not k.startswith("_")} | {"summary": summary_lines(report)}
