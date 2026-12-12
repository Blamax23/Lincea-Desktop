"""Banc d'essai de Verifier (benchmark.py) : verite tiree du dossier corrige,
comparaison de tris, compte rendu HTML/CSV. Edition libre seulement (api.py)."""
import csv
import json

import pytest

from lincea_desktop import api as api_module, benchmark


BENCH_NAME = benchmark.BENCH_DIR


def _passage(clip, number, reliable=True):
    return {"clip": clip, "number": number, "reliable": reliable}


def _write_run(folder, medias, model, machine="mac"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "_MESURES.json").write_text(json.dumps({
        "medias": medias,
        "sessions": [{"modele_yolo": model, "parametres": {"video_margin_seconds": 5.0, "imgsz": 640 if model == "a.pt" else 960},
                      "environnement": {"machine": machine, "systeme": "x"}}],
    }), encoding="utf-8")


def _entry(passages, t=10.0):
    return {"statut": "ok", "passages": passages, "temps_s": t, "duree_video_s": 60.0,
            "etapes_s": {"yolo": t * 0.3, "ocr": t * 0.6}}


@pytest.fixture
def runs(tmp_path):
    """V1 = voiture 12, V2 = voiture 21, V3 = aucune voiture.
    Reference : lit V2 = 12 sans alerte (erreur silencieuse), corrigee a la main.
    Candidat : lit tout juste sauf V3 (invente un 5)."""
    ref = tmp_path / "ref"
    for rel in ("12/V1_p01.MP4", "21/V2_p01.MP4", "_SANS_RESULTAT/V3.MP4"):
        (ref / rel).parent.mkdir(parents=True, exist_ok=True)
        (ref / rel).write_bytes(b"")
    _write_run(ref, {
        "V1.MP4": _entry([_passage("12/V1_p01.MP4", "12")]),
        "V2.MP4": _entry([_passage("12/V2_p01.MP4", "12")]),     # faux : corrige en 21 ensuite
        "V3.MP4": _entry([]),
    }, "a.pt")
    cand = tmp_path / "cand"
    _write_run(cand, {
        "V1.MP4": _entry([_passage("12/V1_p01.MP4", "12")], 12.0),
        "V2.MP4": _entry([_passage("21/V2_p01.MP4", "21")], 12.0),
        "V3.MP4": _entry([_passage("5/V3_p01.MP4", "5")], 12.0),
    }, "b.pt")
    return ref, cand


@pytest.fixture(autouse=True)
def reports_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(benchmark, "REPORTS_ROOT", tmp_path / "Lincea_benchmarks")


def test_truth_comes_from_the_corrected_folder(runs):
    ref, _ = runs
    res = benchmark.make_truth(ref)
    assert (res["files"], res["cars"], res["none"], res["unknown"], res["todo"]) == (3, 2, 1, 0, 0)
    rows = list(csv.DictReader(benchmark.truth_path(ref).read_text(encoding="utf-8-sig").splitlines(), delimiter=";"))
    assert {(r["fichier"], r["numero"]) for r in rows} == {("V1.MP4", "12"), ("V2.MP4", "21"), ("V3.MP4", "aucun")}


def test_unfinished_verification_is_reported(runs):
    ref, _ = runs
    (ref / "_A_VERIFIER" / "7").mkdir(parents=True)
    (ref / "_A_VERIFIER" / "7" / "V9.MP4").write_bytes(b"")
    res = benchmark.make_truth(ref)
    assert res["todo"] == 1 and res["warnings"]      # fichier encore a verifier, absent du tri


def test_report_compares_each_file_against_the_truth(runs):
    ref, cand = runs
    rep = benchmark.build_report(ref, [cand])
    assert rep["labels"] == ["a", "b"] and rep["files"] == 3
    row = {r["label"]: r for r in rep["table"]}["ERREURS SILENCIEUSES (fichiers)"]
    assert row["cells"][0]["text"].startswith("1 ") and row["cells"][1]["text"].startswith("1 ")
    c = rep["candidates"][0]
    assert [i["fichier"] for i in c["improved"]["items"]] == ["V2.MP4"]
    assert [i["fichier"] for i in c["degraded"]["items"]] == ["V3.MP4"]
    assert c["degraded"]["items"][0]["verite"] == "aucun"
    assert c["time_pct"] == 20                                       # 10 s -> 12 s par fichier
    assert any("imgsz" in k for k in rep["params"])                  # reglage different signale
    lines = benchmark.summary_lines(rep)
    assert lines[0].startswith("Réussite globale : a ") and " b " in lines[0]
    assert any(line.startswith("b par rapport à a") for line in lines)


def test_scores_are_percentages_global_first(runs):
    ref, cand = runs
    rep = benchmark.build_report(ref, [cand])
    head = {r["label"]: r for r in rep["scores"]["headline"]}
    ok = head["Réussite globale"]["values"]
    assert ok[0]["total"] == 3 and ok[0]["pct"] == round(ok[0]["count"] / 3 * 100, 1)
    assert rep["scores"]["detail"] and all(r["values"][0]["total"] for r in rep["scores"]["detail"])
    page = benchmark.render_html(rep)
    assert page.index("Score global") < page.index("En détail (pourcentages)") < page.index("Résultats (valeurs brutes)")
    assert "%" in page


def test_compare_only_common_files(runs):
    ref, cand = runs
    medias = json.loads((cand / "_MESURES.json").read_text(encoding="utf-8"))
    del medias["medias"]["V3.MP4"]
    (cand / "_MESURES.json").write_text(json.dumps(medias), encoding="utf-8")
    rep = benchmark.build_report(ref, [cand])
    assert rep["files"] == 2 and any("fichiers communs" in n for n in rep["notes"])


def test_two_candidates_and_same_model_names(runs, tmp_path):
    ref, cand = runs
    other = tmp_path / "cand2"
    other.mkdir()
    (other / "_MESURES.json").write_text((cand / "_MESURES.json").read_text(encoding="utf-8"), encoding="utf-8")
    rep = benchmark.build_report(ref, [cand, other])
    assert rep["labels"] == ["a", "b", "b (2)"] and len(rep["candidates"]) == 2


def test_refuses_what_is_not_a_sorted_folder(runs, tmp_path):
    ref, _ = runs
    empty = tmp_path / "vide"
    empty.mkdir()
    with pytest.raises(benchmark.BenchError):
        benchmark.describe_run(empty)
    with pytest.raises(benchmark.BenchError, match="au moins un tri"):
        benchmark.build_report(ref, [])
    with pytest.raises(benchmark.BenchError, match="lui-même"):
        benchmark.build_report(ref, [ref])


def test_saved_report_is_a_readable_page_and_a_table(runs):
    ref, cand = runs
    rep = benchmark.build_report(ref, [cand])
    saved = benchmark.save_report(rep)
    page = open(saved["page"], encoding="utf-8").read()
    assert "Compte rendu du banc d'essai" in page and "V3.MP4" in page and "ERREURS SILENCIEUSES" in page
    rows = list(csv.reader(open(saved["folder"] + "/details.csv", encoding="utf-8-sig"), delimiter=";"))
    assert len(rows) == 4 and rows[0][:2] == ["fichier", "verite"]
    assert saved["folder"].startswith(str(benchmark.REPORTS_ROOT))


def test_html_escapes_folder_and_model_names(runs, tmp_path):
    ref, cand = runs
    evil = tmp_path / "a&b'x"   # < et > sont interdits dans un nom de dossier Windows
    evil.mkdir()
    _write_run(evil, json.loads((cand / "_MESURES.json").read_text(encoding="utf-8"))["medias"], "")
    data = json.loads((evil / "_MESURES.json").read_text(encoding="utf-8"))
    data["sessions"] = []
    (evil / "_MESURES.json").write_text(json.dumps(data), encoding="utf-8")
    page = benchmark.render_html(benchmark.build_report(ref, [evil]))
    assert "a&b'x" not in page and "a&amp;b&#x27;x" in page


# ── Detection ou lecture ? ───────────────────────────────────────────────────
def test_causes_are_noted_in_verifier_and_split_the_errors(runs):
    ref, cand = runs
    # V2 etait lu 12 par le modele et rangé en 21 par l'utilisateur : cause « detection » notee.
    benchmark.record_cause(ref, "12/V2_p01.MP4", "21/V2_p01.MP4", "21", "detection")
    benchmark.record_cause(ref, "12/V1_p01.MP4", "12/V1_p01.MP4", "12", "lecture")      # confirmation : rien
    assert list(benchmark._load_causes(ref)) == ["V2_p01.MP4"]
    rep = benchmark.build_report(ref, [cand])
    causes = rep["causes"]
    assert causes["available"] and causes["reference"] == {"lecture": 0, "detection": 1, "mixte": 0, "non_precisee": 0}
    c = causes["candidates"][0]
    assert c["sort"]["detection"] == {"total": 1, "justes": 1, "a_verifier": 0, "faux": 0}     # B corrige V2
    assert c["new_total"] == 1 and c["new"] == {"detection": 0, "lecture": 0, "ambigu": 1}    # V3 : mauvais numero
    assert any("1/1 de détection" in line for line in benchmark.summary_lines(rep))
    assert "Détection ou lecture" in benchmark.render_html(rep)


def test_no_car_and_missed_car_are_always_detection(runs):
    ref, _ = runs
    benchmark.record_cause(ref, "12/V3_p01.MP4", "_SANS_RESULTAT/V3.MP4", "_SANS_RESULTAT", "lecture")
    assert benchmark._load_causes(ref)["V3.MP4"]["cause"] == "detection"


def test_undo_forgets_the_cause_and_missing_causes_are_explained(runs):
    ref, cand = runs
    benchmark.record_cause(ref, "12/V2_p01.MP4", "21/V2_p01.MP4", "21", "lecture")
    benchmark.forget_cause(ref, "21/V2_p01.MP4")
    assert benchmark._load_causes(ref) == {}
    rep = benchmark.build_report(ref, [cand])
    assert rep["causes"]["available"] is False and "aucune cause notée" in benchmark.summary_lines(rep)[-1]


def test_api_records_the_cause_only_in_the_free_edition(monkeypatch, tmp_path, runs):
    ref, _ = runs
    for required, expected in ((True, False), (False, True)):
        (ref / BENCH_NAME).mkdir(exist_ok=True)
        for f in (ref / BENCH_NAME).glob("causes.json"):
            f.unlink()
        api = _api(monkeypatch, tmp_path, required)
        api.verify_open(str(ref))
        src = next((ref / "12").glob("V1_p01.MP4"), None) or next((ref / "21").glob("*.MP4"))
        rel = src.relative_to(ref).as_posix()
        target = "21" if src.parent.name == "12" else "12"
        res = api.verify_move(rel, target, "detection")
        assert "error" not in res
        assert (benchmark._load_causes(ref) != {}) is expected
        api.verify_restore(res["rel"], rel.rsplit("/", 1)[0])


# ── API : edition libre seulement ────────────────────────────────────────────
def _api(monkeypatch, tmp_path, license_required):
    monkeypatch.setattr(api_module, "LICENSE_REQUIRED", license_required)
    monkeypatch.setattr(api_module.licensing, "load", lambda: None)
    api = api_module.Api()
    return api


def test_bench_is_refused_in_the_licensed_edition(monkeypatch, tmp_path, runs):
    ref, cand = runs
    api = _api(monkeypatch, tmp_path, True)
    api.verify_open(str(ref))
    assert api.bootstrap()["benchmark"] is False
    assert "édition libre" in api.bench_truth()["error"]
    assert "édition libre" in api.bench_report([str(cand)])["error"]
    assert "édition libre" in api.bench_open(str(benchmark.REPORTS_ROOT))["error"]


def test_bench_in_the_free_edition(monkeypatch, tmp_path, runs):
    ref, cand = runs
    api = _api(monkeypatch, tmp_path, False)
    assert api.bootstrap()["benchmark"] is True
    assert "Ouvre d'abord" in api.bench_truth()["error"]
    api.verify_open(str(ref))
    assert api.bench_truth()["files"] == 3
    res = api.bench_report([str(cand)])
    assert res["files"] == 3 and res["page"].endswith("compte-rendu.html") and res["summary"]
    assert "hors du dossier" in api.bench_open(str(tmp_path))["error"]
    opened = []
    monkeypatch.setattr(api, "open_folder", lambda p: opened.append(p) or True)
    assert api.bench_open(res["page"]) is True and opened == [str(__import__("pathlib").Path(res["page"]).resolve())]
