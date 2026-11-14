"""Mesure de la coupe du montage : echantillon, notes, comparaison aux notes."""
import json
import pytest

from lincea_desktop import cutbench, montage_engine as me
from test_montage_engine import FakeCarModel, make_video, rec, write_progress


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(cutbench, "ROOT", tmp_path / "coupes")
    me._progress_cache.clear()


def sorted_folder(tmp_path, n=6):
    """Dossier trie : numeros 1..n, un clip chacun (voiture de 3 a 6 s ; numero lu de 4 a 5 s)."""
    root = tmp_path / "tri"
    records = {}
    for i in range(1, n + 1):
        (root / str(i)).mkdir(parents=True)
        make_video(root / str(i) / f"C{i:04d}.MP4", seconds=10, audio=False, size="640x360", fps=25)
        records.update(rec(root, f"C{i:04d}.MP4", str(i), 4.0, 5.0))
    write_progress(root, records)
    return root


def test_judge_counts_what_the_viewer_misses():
    # voiture de 3 a 9 s ; fenetre du numero 6-7 : le clip va de 4 a 9 s -> entree coupee d'1 s
    j = cutbench.judge((3.0, 9.0), (6.0, 7.0), 12.0)
    assert j["cut_in"] == pytest.approx(1.0) and j["cut_out"] == pytest.approx(0.0)
    # fenetre large 2-9 s (clip de 0 a 11 s) : rien de coupe, mais 5 s de vide de chaque cote
    j = cutbench.judge((5.0, 6.0), (2.0, 9.0), 12.0)
    assert j["cut_in"] == 0 and j["cut_out"] == 0 and j["empty"] == pytest.approx(5.0 + 5.0)


def test_pick_mixes_night_and_day_and_spreads_numbers():
    cands = [{"rel": f"{n}/c{k}.MP4", "number": str(n), "duration": 10, "luma": 20 if k % 2 else 120}
             for n in range(10) for k in range(4)]
    picked = cutbench.pick(cands, n=10, seed=3)
    assert len(picked) == 10 and len({c["rel"] for c in picked}) == 10
    assert sum(1 for c in picked if c["luma"] < cutbench.NIGHT_LUMA) == 4          # 40 % de nuit
    assert len({c["number"] for c in picked}) == 10                                 # un clip par numero
    assert cutbench.pick(cands, n=10, seed=3) == picked                              # reproductible


def test_notes_are_saved_outside_the_sorted_folder_and_validated(tmp_path):
    root = sorted_folder(tmp_path)
    data = cutbench.start_set(root, n=5)
    assert len(data["clips"]) == 5 and data["noted"] == 0
    rel = data["clips"][0]["rel"]
    data = cutbench.mark(root, rel, 2.5, 7.0)
    assert data["noted"] == 1 and data["clips"][[c["rel"] for c in data["clips"]].index(rel)]["arrival"] == 2.5
    assert not (root / "notes.json").exists() and str(cutbench.ROOT) in data["dir"]
    with pytest.raises(cutbench.CutError, match="précéder"):
        cutbench.mark(root, rel, 7.0, 2.0)
    with pytest.raises(cutbench.CutError, match="échantillon"):
        cutbench.mark(root, "autre/C1.MP4", 1, 2)
    assert cutbench.start_set(root)["noted"] == 1       # relancer ne tire pas un autre echantillon : les notes restent


def test_start_set_needs_enough_clips(tmp_path):
    root = sorted_folder(tmp_path, n=3)
    with pytest.raises(cutbench.CutError, match="Pas assez"):
        cutbench.start_set(root)


def test_evaluate_compares_the_number_window_and_the_car_model(tmp_path, monkeypatch):
    root = sorted_folder(tmp_path)
    data = cutbench.start_set(root, n=5)
    for c in data["clips"]:
        cutbench.mark(root, c["rel"], 3.0, 6.0)       # la voiture est la de 3 a 6 s
    import ultralytics
    monkeypatch.setattr(ultralytics, "YOLO", lambda path: FakeCarModel())
    rep = cutbench.evaluate(root, {"voiture": tmp_path / "car.pt"})
    assert rep["methods"] == ["numero", "voiture"] and rep["evaluated"] == 5
    # Numero lu de 4 a 5 s + 2 s de marge = 2 a 7 s : la voiture (3-6 s) n'est jamais coupee, mais 1 s de vide de chaque cote
    assert rep["all"]["numero"]["cut_in"] == 0 and rep["all"]["numero"]["empty_mean"] > 1.5
    # Suivi de la voiture : fenetre 3-6 s, marges 1-8 s -> plus de vide, jamais de coupe
    assert rep["all"]["voiture"]["cut_in"] == 0 and rep["all"]["voiture"]["cut_out"] == 0
    assert rep["all"]["voiture"]["err_median"] < rep["all"]["numero"]["err_median"]
    page = tmp_path / "coupes"
    assert any(page.rglob("mesure.json")) and any(page.rglob("details.csv"))
    assert json.loads(next(page.rglob("mesure.json")).read_text())["evaluated"] == 5


def test_evaluate_needs_notes(tmp_path):
    root = sorted_folder(tmp_path)
    cutbench.start_set(root, n=5)
    with pytest.raises(cutbench.CutError, match="Note d'abord"):
        cutbench.evaluate(root, {})


def test_start_set_says_when_the_videos_were_emptied(tmp_path):
    root = sorted_folder(tmp_path)
    for clip in root.glob("*/*.MP4"):
        clip.write_bytes(b"")       # espace libere : fichiers a 0 octet
    with pytest.raises(cutbench.CutError, match="vides ou illisibles"):
        cutbench.start_set(root)


def test_tilt_and_engine_marks_are_optional_and_saved(tmp_path):
    root = sorted_folder(tmp_path)
    data = cutbench.start_set(root, n=5)
    rel = data["clips"][0]["rel"]
    row = lambda d: next(c for c in d["clips"] if c["rel"] == rel)
    assert row(data)["tilt"] is None and row(data)["engine"] is None
    data = cutbench.mark(root, rel, 2.5, 7.0, False, 7.8, 9.1)
    assert (row(data)["tilt"], row(data)["engine"]) == (7.8, 9.1) and data["noted"] == 1   # ne conditionnent pas « note »
    data = cutbench.mark(root, rel, 2.5, 7.0, False, None, 9.1)                            # effacer une marque
    assert (row(data)["tilt"], row(data)["engine"]) == (None, 9.1)
    assert cutbench.load(root)["clips"][[c["rel"] for c in data["clips"]].index(rel)]["engine"] == 9.1
