"""Page Monter, cote Python : clips d'un dossier, sortie par defaut, logo,
et lancement via l'API (moteur de montage remplace)."""
import time

import pytest

from lincea_desktop import montage_job, sort_job
from lincea_desktop.api import Api


@pytest.fixture
def sorted_out(tmp_path, monkeypatch):
    root = tmp_path / "sortie"
    (root / "12").mkdir(parents=True)
    for name in ("C10.MP4", "C9.MP4", "C9_p01_00h00m02s.jpg", "._C9.MP4"):
        (root / "12" / name).write_bytes(b"x")
    (root / "45").mkdir()
    (root / "_A_VERIFIER" / "7").mkdir(parents=True)
    (root / "_A_VERIFIER" / "7" / "C1.MP4").write_bytes(b"x")
    (root / "_PROGRESS.json").write_text("{}")
    from lincea_desktop import montage_engine
    monkeypatch.setattr(montage_engine, "probe", lambda p: {"duration": 12.5})
    return root


def test_clips_are_videos_in_natural_order(sorted_out):
    clips = montage_job.list_clips(str(sorted_out / "12"))
    assert [c["name"] for c in clips] == ["C9.MP4", "C10.MP4"]
    assert clips[0]["duration"] == 12.5


def test_numbers_with_videos_only(sorted_out):
    assert [n["name"] for n in montage_job.numbers_of(str(sorted_out))] == ["12"]


def test_default_output_goes_to_montages_folder(sorted_out, tmp_path):
    assert montage_job.default_output(str(sorted_out / "12")) == str(sorted_out / "_MONTAGES" / "12.mp4")
    other = tmp_path / "rushes"
    other.mkdir()
    assert montage_job.default_output(str(other)) == str(tmp_path / "montage_rushes.mp4")


def test_logo_preview_only_reads_the_imported_logo(tmp_path, monkeypatch):
    from PIL import Image
    monkeypatch.setattr(montage_job, "CACHE_DIR", tmp_path)
    src = tmp_path / "ecurie.png"
    Image.new("RGB", (800, 300), "red").save(src)
    res = montage_job.import_logo(str(src))
    assert res["name"] == "ecurie.png" and res["preview"].startswith("data:image/png;base64,")
    assert montage_job.logo_preview(str(src)) is None      # pas le logo importe


def test_api_starts_a_montage_with_ordered_clips(sorted_out, monkeypatch, tmp_path):
    monkeypatch.setattr("lincea_desktop.api.LICENSE_REQUIRED", False)
    monkeypatch.setattr(sort_job, "Awake", lambda *_a: type("K", (), {"start": lambda s: None, "stop": lambda s: None})())
    seen = {}

    def fake_build(items, metadata, out_path, model_path, margin_before, margin_after, intro_max,
                   on_event, stop_event, mode):
        seen.update(items=[i["path"] for i in items], meta=metadata, out=out_path,
                    margins=(margin_before, margin_after), mode=mode, cuts=[i.get("start") for i in items])
        on_event({"type": "auto_done", "output": out_path, "ok": True})
        return True

    from lincea_desktop import montage_engine
    monkeypatch.setattr(montage_engine, "build_auto_montage", fake_build)
    models = tmp_path / "models"
    models.mkdir()
    (models / "apex-2.pt").write_bytes(b"")
    monkeypatch.setattr(montage_job, "MODELS_DIR", models)

    clips = [str(sorted_out / "12" / "C10.MP4"), str(sorted_out / "12" / "C9.MP4")]
    api = Api()
    assert api.start_montage({"clips": clips, "metadata": {"rallye": " Mont-Blanc "},
                              "output": str(tmp_path / "film"), "margin": "1,5", "mode": "compact"}) == {"ok": True}
    events = []
    for _ in range(200):
        events += api.poll()["events"]
        if events and events[-1]["type"] == "all_done":
            break
        time.sleep(0.02)
    assert seen["items"] == clips                     # l'ordre choisi est respecte
    assert seen["meta"]["rallye"] == "Mont-Blanc" and seen["out"].endswith("film.mp4")
    assert seen["margins"] == (1.5, 1.5) and seen["mode"] == "compact"     # ancienne « margin » : avant et apres
    assert seen["cuts"] == [None, None]
    assert [e["type"] for e in events] == ["auto_done", "all_done"]


def test_montage_refuses_missing_clips(sorted_out):
    with pytest.raises(ValueError, match="introuvable"):
        montage_job.start_montage([str(sorted_out / "absent.MP4")], {}, "x.mp4", 2, 2, 7)


def test_saved_montage_settings_merge_with_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(sort_job, "SETTINGS_FILE", tmp_path / "r.json")
    s = sort_job.load_settings()
    s["montage"] = {"rallye": "Mont-Blanc"}
    sort_job.save_settings(s)
    again = sort_job.load_settings()["montage"]
    assert again["rallye"] == "Mont-Blanc" and again["margin_before"] == "2" and again["manual"] is False


def test_old_single_margin_becomes_before_and_after(tmp_path, monkeypatch):
    monkeypatch.setattr(sort_job, "SETTINGS_FILE", tmp_path / "r.json")
    (tmp_path / "r.json").write_text('{"montage": {"margin": "3", "rallye": "X"}}')
    m = sort_job.load_settings()["montage"]
    assert (m["margin_before"], m["margin_after"], m["rallye"]) == ("3", "3", "X") and "margin" not in m


def test_manual_cuts_are_passed_to_the_engine(tmp_path, monkeypatch):
    monkeypatch.setattr(sort_job, "Awake", lambda *_a: type("K", (), {"start": lambda s: None, "stop": lambda s: None})())
    seen = {}
    from lincea_desktop import montage_engine
    monkeypatch.setattr(montage_engine, "build_auto_montage",
                        lambda items, meta, *a, **k: seen.update(items=items, meta=meta))
    models = tmp_path / "models"
    models.mkdir()
    (models / "apex-2.pt").write_bytes(b"")
    monkeypatch.setattr(montage_job, "MODELS_DIR", models)
    clips = []
    for n in ("A.MP4", "B.MP4", "C.MP4"):
        (tmp_path / n).write_bytes(b"x")
        clips.append(str(tmp_path / n))
    job = montage_job.start_montage(clips, {"numero": " 12 "}, str(tmp_path / "f.mp4"), "1", "3", "7",
                                    cuts=[{"start": 1, "end": 9.5, "arrival": 4}, None, {"start": 5, "end": 2}])
    for _ in range(200):
        if not job.running:
            break
        time.sleep(0.01)
    assert seen["items"][0] == {"path": clips[0], "start": 1.0, "end": 9.5, "arrival": 4.0}
    assert seen["items"][1] == {"path": clips[1]}
    assert seen["items"][2] == {"path": clips[2]}            # fin avant le debut : coupe ignoree
    assert seen["meta"]["numero"] == "12"


def test_car_tracking_needs_the_car_model(sorted_out, monkeypatch, tmp_path):
    monkeypatch.setattr("lincea_desktop.api.LICENSE_REQUIRED", False)
    models = tmp_path / "models"
    models.mkdir()
    (models / "apex-2.pt").write_bytes(b"")
    monkeypatch.setattr(montage_job, "MODELS_DIR", models)
    monkeypatch.setattr(montage_job, "CAR_MODEL_DIRS", [tmp_path / "pas-la"])
    monkeypatch.delenv("LINCEA_CAR_MODEL", raising=False)
    clip = next((sorted_out / "12").iterdir())
    with pytest.raises(ValueError, match="modèle de détection des voitures"):
        montage_job.start_montage([str(clip)], {}, str(tmp_path / "m.mp4"), 2, 2, 7, car_cut=True)
    with pytest.raises(ValueError, match="modèle de détection des voitures"):
        montage_job.plan_windows([str(clip)], 2, 2, 7, car_cut=True)


def test_car_model_is_found_in_its_own_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("LINCEA_CAR_MODEL", raising=False)
    car = tmp_path / "car"
    car.mkdir()
    monkeypatch.setattr(montage_job, "CAR_MODEL_DIRS", [car])
    assert montage_job.resolve_car_model() is None
    (car / "car.pt").write_bytes(b"")
    assert montage_job.resolve_car_model() == car / "car.pt"
    other = tmp_path / "autre.pt"
    other.write_bytes(b"")
    monkeypatch.setenv("LINCEA_CAR_MODEL", str(other))
    assert montage_job.resolve_car_model() == other


def test_api_passes_the_car_option_and_reports_the_model(sorted_out, monkeypatch, tmp_path):
    monkeypatch.setattr("lincea_desktop.api.LICENSE_REQUIRED", False)
    monkeypatch.setattr(sort_job, "Awake", lambda *_a: type("K", (), {"start": lambda s: None, "stop": lambda s: None})())
    car = tmp_path / "car.pt"
    car.write_bytes(b"")
    monkeypatch.setenv("LINCEA_CAR_MODEL", str(car))
    seen = {}

    def fake_build(items, metadata, out_path, model_path, margin_before, margin_after, intro_max,
                   on_event, stop_event, mode, car_model_path=None):
        seen["car"] = car_model_path
        on_event({"type": "auto_done", "output": out_path, "ok": True})
        return True

    from lincea_desktop import montage_engine
    monkeypatch.setattr(montage_engine, "build_auto_montage", fake_build)
    models = tmp_path / "models"
    models.mkdir()
    (models / "apex-2.pt").write_bytes(b"")
    monkeypatch.setattr(montage_job, "MODELS_DIR", models)
    from lincea_desktop.api import Api
    api = Api()
    clip = next((sorted_out / "12").iterdir())
    assert api.montage_clips(str(sorted_out / "12"))["car_model"] is True
    assert api.start_montage({"clips": [str(clip)], "output": str(tmp_path / "m.mp4"), "car_cut": True}) == {"ok": True}
    events = []
    for _ in range(200):
        events += api.poll()["events"]
        if events and events[-1]["type"] == "all_done":
            break
        time.sleep(0.02)
    assert seen.get("car") == str(car)
