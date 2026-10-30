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
import re
from datetime import datetime
from pathlib import Path

import bench
from log_setup import get_logger

from .verify import Verifier, VerifyError

log = get_logger("desktop")

REPORTS_ROOT = Path.home() / "Lincea_benchmarks"
BENCH_DIR = "_BANC"
TRUTH_NAME = "verite.csv"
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
        "files": len(common), "table": table, "stages": stages, "params": diff, "notes": notes,
        "candidates": candidates, "_runs": runs, "_common": sorted(common),
    }


def summary_lines(report) -> list:
    """Phrases de synthese, dans l'ordre d'importance (erreurs silencieuses d'abord)."""
    lines = []
    ref = report["reference"]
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

    out.append("<h2>Résultats</h2><table><tr><th>Critère</th>" +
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
