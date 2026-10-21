"""Mesures (perf.py, _MESURES.json) et banc d'essai (bench.py) : verite tiree
d'une sortie corrigee, verdicts, comparaison de deux tris."""
import json
import shutil
from pathlib import Path

import pytest

import bench
import engine
import perf
from test_pipeline_move_stop import FakeYolo, _fake_decide, _make_video


# ── perf ─────────────────────────────────────────────────────────────────────
def test_nested_stages_are_exclusive():
    rec = perf.Recorder()
    with perf.recording(rec):
        with perf.stage("parent"):
            with perf.stage("enfant"):
                sum(range(20000))
        perf.count("n", 2)
        perf.count("n")
    assert set(rec.stages) == {"parent", "enfant"}
    assert rec.stages["parent"] < rec.stages["enfant"]  # le travail est dans l'enfant
    assert rec.calls == {"parent": 1, "enfant": 1}
    assert rec.counts == {"n": 3}


def test_stage_outside_recording_is_a_noop():
    with perf.stage("x"):
        perf.count("y")
    assert perf.active() is None


def test_bench_folder_names_match_engine():
    assert bench.DOUBT_FOLDER == engine.DOUBT_FOLDER
    assert bench.NO_RESULT_FOLDER == engine.NO_RESULT_FOLDER
    assert bench.PROGRESS_FILE == engine.PROGRESS_FILE
    assert bench.MEASURES_FILE == engine.MEASURES_FILE


# ── tri de bout en bout (YOLO/OCR remplaces) -> _MESURES.json ────────────────
@pytest.fixture
def sorted_run(tmp_path, monkeypatch):
    inp = tmp_path / "entree"
    (inp / "ES1").mkdir(parents=True)
    _make_video(inp / "ES1" / "a.avi")
    _make_video(inp / "ES1" / "b.avi")
    _make_video(inp / "vide.avi")
    model_file = tmp_path / "fake.pt"
    model_file.write_bytes(b"")

    class Yolo(FakeYolo):
        def __call__(self, frame, **kw):
            self.found = frame.mean() < 200 and self.video != "vide"
            return super().__call__(frame, **kw)

    yolo = Yolo()

    def run(out, number="12"):
        monkeypatch.setattr(engine, "_load_yolo_and_ocr",
                            lambda *_a, **_k: (yolo, {}, None, None))
        monkeypatch.setattr(engine, "_decide_passage", _fake_decide(number))
        real = engine._analyze_video

        def analyze(run_, video_file, *a, **k):
            yolo.video = video_file.stem
            return real(run_, video_file, *a, **k)
        monkeypatch.setattr(engine, "_analyze_video", analyze)
        return engine.run_basic_pipeline(str(inp), str(out), str(model_file), resume=False)

    return run, tmp_path


def test_run_writes_measures(sorted_run):
    run, tmp = sorted_run
    run(tmp / "s1")
    data = json.loads((tmp / "s1" / engine.MEASURES_FILE).read_text(encoding="utf-8"))
    assert set(data["medias"]) == {"ES1/a.avi", "ES1/b.avi", "vide.avi"}
    a = data["medias"]["ES1/a.avi"]
    assert a["statut"] == "success" and a["passages"][0]["number"] == "12"
    assert a["compteurs"]["images_decodees"] == 30
    assert a["compteurs"]["images_apex"] > 0
    assert {"decodage", "apex", "decision", "rangement"} <= set(a["etapes_s"])
    assert a["duree_video_s"] == pytest.approx(30 / 25)
    session = data["sessions"][-1]
    assert session["parametres"]["yolo_imgsz"] == 512
    assert "machine" in session["environnement"]


def test_truth_from_corrected_output_and_evaluation(sorted_run):
    run, tmp = sorted_run
    out = tmp / "s1"
    run(out)
    # Verification : b.avi est en fait la 45.
    (out / "45").mkdir()
    shutil.move(str(out / "12" / "b.avi"), str(out / "45" / "b.avi"))
    rows, warnings = bench.build_truth(out)
    by_file = {r["fichier"]: r["numero"] for r in rows}
    assert by_file == {"ES1/a.avi": "12", "ES1/b.avi": "45", "vide.avi": bench.NONE}
    assert not warnings and not any(r["alerte"] for r in rows)

    truth_csv = tmp / "verite.csv"
    bench.write_truth(rows, truth_csv)
    m = bench.evaluate(out, bench.load_truth(truth_csv))
    assert m["medias"] == 3
    assert m["verdicts"]["juste"] == 2          # a.avi et vide.avi
    assert m["verdicts"]["erreur"] == 1         # b.avi rangee 12 « fiable »
    assert m["detail"]["ES1/b.avi"]["erreurs"] == ["12"]
    assert m["temps_total_s"] > 0 and m["etapes_s"]["apex"] > 0


def test_compare_lists_regressions(sorted_run, capsys):
    run, tmp = sorted_run
    run(tmp / "A", number="12")
    run(tmp / "B", number="77")
    truth = {"ES1/a.avi": [{"numero": "12", "entree_s": None, "sortie_s": None}],
             "ES1/b.avi": [{"numero": "12", "entree_s": None, "sortie_s": None}]}
    a, b = bench.compare(tmp / "A", tmp / "B", truth)
    assert a["verdicts"]["juste"] == 2 and b["verdicts"]["erreur"] == 2
    bench.print_comparison(a, b)
    text = capsys.readouterr().out
    assert "Dégradés (2)" in text


def test_truth_flags_unverified_and_deleted(sorted_run):
    run, tmp = sorted_run
    out = tmp / "s1"
    run(out)
    (out / engine.DOUBT_FOLDER / "12").mkdir(parents=True)
    shutil.move(str(out / "12" / "a.avi"), str(out / engine.DOUBT_FOLDER / "12" / "a.avi"))
    (out / "12" / "b.avi").unlink()
    rows, _ = bench.build_truth(out)
    by_file = {r["fichier"]: r for r in rows}
    assert "non vérifié" in by_file["ES1/a.avi"]["alerte"]
    assert by_file["ES1/b.avi"]["numero"] == bench.NONE
    assert "supprimé" in by_file["ES1/b.avi"]["alerte"]


# ── verdicts ────────────────────────────────────────────────────────────────
def _entry(*passages):
    return {"passages": [{"number": n, "reliable": r} for n, r in passages]}


def _rows(*numbers):
    return [{"numero": n, "entree_s": None, "sortie_s": None} for n in numbers]


@pytest.mark.parametrize("truth, passages, verdict", [
    (["12"], [("12", True)], "juste"),
    (["12"], [("12", False)], "a_verifier"),
    (["12"], [("13", True)], "erreur"),
    (["12"], [("13", False)], "a_verifier"),
    (["12"], [(None, False)], "a_verifier"),
    (["12"], [], "oubli"),
    (["12", "45"], [("12", True)], "oubli"),
    ([bench.NONE], [], "juste"),
    ([bench.NONE], [("26", True)], "erreur"),
])
def test_judge(truth, passages, verdict):
    assert bench.judge(_rows(*truth), _entry(*passages))["verdict"] == verdict


def test_cut_coverage_uses_margin():
    rows = [{"numero": "12", "entree_s": 10.0, "sortie_s": 20.0}]
    entry = {"passages": [{"number": "12", "reliable": True, "start_sec": 13.0, "end_sec": 19.0}]}
    (t,) = bench._timing_errors(rows, entry, margin=2.0)
    assert t["ecart_debut"] == 3.0 and not t["couvert"]
    (t,) = bench._timing_errors(rows, entry, margin=5.0)
    assert t["couvert"]


def test_upper_bound_zero_errors_is_about_three_over_n():
    assert 0.01 < bench.upper_bound_95(0, 200) < 0.02


def test_quick_subset_is_stable_and_prefers_hard_cases(tmp_path):
    truth = {f"v{i:03d}.mp4": _rows(str(i + 1)) for i in range(100)}
    truth["vide.mp4"] = _rows(bench.NONE)
    truth["deux.mp4"] = _rows("7", "8")
    s1 = bench.pick_quick_subset(truth, 20)
    assert s1 == bench.pick_quick_subset(truth, 20)
    assert len(s1) == 20 and {"vide.mp4", "deux.mp4"} <= set(s1)

    src = tmp_path / "src"
    src.mkdir()
    (src / "vide.mp4").write_bytes(b"x")
    assert bench.copy_subset(["vide.mp4"], src, tmp_path / "dst") == 1
    assert (tmp_path / "dst" / "vide.mp4").read_bytes() == b"x"


def test_load_truth_accepts_excel_comma_decimals(tmp_path):
    p = Path(tmp_path / "v.csv")
    p.write_text("fichier;numero;entree_s;sortie_s;alerte;remarque\n"
                 "a.mp4;12;3,5;9;;\nb.mp4;aucun;;;;\n", encoding="utf-8-sig")
    t = bench.load_truth(p)
    assert t["a.mp4"][0]["entree_s"] == 3.5
    assert t["b.mp4"][0]["numero"] == bench.NONE
