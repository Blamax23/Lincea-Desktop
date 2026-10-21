"""Page Trier, cote Python : traduction des reglages (identique a l'app
actuelle), lancement d'un tri et relecture des evenements par l'interface."""
import time

import pytest

from lincea_desktop import sort_job
from lincea_desktop.api import Api


@pytest.fixture
def folders(tmp_path, monkeypatch):
    models = tmp_path / "models"
    models.mkdir()
    (models / "apex-2.pt").write_bytes(b"")
    monkeypatch.setattr(sort_job, "MODELS_DIR", models)
    monkeypatch.setattr(sort_job, "SETTINGS_FILE", tmp_path / "reglages.json")
    monkeypatch.setattr("lincea_desktop.api.LICENSE_REQUIRED", False)  # edition sans licence
    inp = tmp_path / "videos"
    inp.mkdir()
    return inp, tmp_path / "sortie"


def _settings(inp, out, **kw):
    s = sort_job.load_settings()
    s.update(input_dir=str(inp), output_dir=str(out), model_file="apex-2.pt", **kw)
    return s


def test_default_video_params_match_current_app(folders):
    """Memes valeurs que ClassifyPage.start() avec ses reglages par defaut."""
    inp, out = folders
    mode, model, params = sort_job.build_params(_settings(inp, out))
    assert mode == "video" and model.endswith("apex-2.pt")
    assert params == {
        "frame_step": 3, "target_analyze_fps": 0.0, "resume": True,
        "passage_gap_seconds": 2.0, "min_passage_distinct_frames": 2, "multi_passage": False,
        "video_output": True, "video_margin_seconds": 5.0, "move_video": False,
        "startlist_path": None, "startlist_strict": False, "ocr_choice": "server",
        "early_accept": False, "fast_variants": False, "recognition_only": True, "debug": False,
        "yolo_imgsz": 960, "top_k_candidates": 30, "yolo_conf": 0.20,
        "ocr_min_confidence": 0.20, "sharpness_min": 15.0, "min_distinct_frames": 2,
    }


def test_photo_params_drop_video_only_settings(folders):
    inp, out = folders
    mode, _m, params = sort_job.build_params(_settings(inp, out, mode="photo", move=True))
    assert mode == "photo"
    assert params["move_photo"] is True
    assert not {"multi_passage", "frame_step", "min_distinct_frames", "move_video"} & set(params)


def test_bad_numbers_fall_back_to_defaults(folders):
    inp, out = folders
    s = _settings(inp, out, target_fps="12", video_output=False, passage_gap="1,5")
    s["adv"]["yolo_imgsz"] = ""
    _mode, _m, params = sort_job.build_params(s)
    assert params["target_analyze_fps"] == 0.0       # plus reglable : toujours automatique
    assert params["video_output"] is True            # les videos sont toujours rangees
    assert params["passage_gap_seconds"] == 1.5      # virgule francaise acceptee
    assert params["yolo_imgsz"] == 960


@pytest.mark.parametrize("change, message", [
    ({"input_dir": ""}, "entrée"),
    ({"output_dir": ""}, "sortie"),
    ({"model_file": "absent.pt"}, "modèle"),
])
def test_incomplete_settings_are_refused(folders, change, message):
    inp, out = folders
    with pytest.raises(ValueError, match=message):
        sort_job.build_params({**_settings(inp, out), **change})


def test_settings_round_trip(folders):
    s = sort_job.load_settings()
    s["input_dir"] = "/videos"
    s["adv"]["yolo_imgsz"] = "1280"
    s["inconnu"] = "ignoré"
    sort_job.save_settings(s)
    again = sort_job.load_settings()
    assert again["input_dir"] == "/videos" and again["adv"]["yolo_imgsz"] == "1280"
    assert "inconnu" not in again


def test_pretty_model_names():
    assert sort_job.pretty_model_name("apex-2-nano.pt") == "Apex 2 Nano"


def test_api_runs_a_sort_and_streams_events(folders, monkeypatch):
    """Tri complet via l'API (moteur remplace) : l'interface recoit les
    evenements, puis all_done en dernier, et l'estimation est calibree."""
    inp, out = folders
    seen = {}

    def fake_pipeline(on_event, stop_event, media_mode, **kw):
        seen.update(kw, media_mode=media_mode)
        on_event({"type": "scan_done", "total_videos": 1})
        on_event({"type": "video_done", "index": 1, "total": 1, "status": "success", "number": "12"})
        on_event({"type": "finished", "summary": {"processed": 1, "elapsed_seconds": 4.0}})

    import engine_router
    monkeypatch.setattr(engine_router, "run_pipeline_for_model", fake_pipeline)
    timings = {}
    monkeypatch.setattr(sort_job, "load_timing_stats", lambda: timings)
    monkeypatch.setattr(sort_job, "save_timing_stats", lambda s: timings.update(s))
    monkeypatch.setattr(sort_job, "KeepAwake", lambda: type("K", (), {"start": lambda s: None, "stop": lambda s: None})())

    api = Api()
    assert api.start_sort(_settings(inp, out)) == {"ok": True}
    events = []
    deadline = time.time() + 5
    while time.time() < deadline:
        res = api.poll()
        events += res["events"]
        if events and events[-1]["type"] == "all_done":
            break
        time.sleep(0.02)
    assert [e["type"] for e in events] == ["scan_done", "video_done", "finished", "all_done"]
    assert seen["media_mode"] == "video" and seen["output_dir"] == str(out)
    assert api.poll()["running"] is False
    assert list(timings.values())[0] == {"avg": 4.0, "n": 1}


def test_api_refuses_a_second_job_while_running(folders, monkeypatch):
    inp, out = folders
    import engine_router
    import threading
    release = threading.Event()
    monkeypatch.setattr(engine_router, "run_pipeline_for_model", lambda **kw: release.wait(5))
    monkeypatch.setattr(sort_job, "KeepAwake", lambda: type("K", (), {"start": lambda s: None, "stop": lambda s: None})())
    api = Api()
    assert api.start_sort(_settings(inp, out)) == {"ok": True}
    assert "déjà en cours" in api.start_sort(_settings(inp, out))["error"]
    release.set()


def test_api_reports_errors_instead_of_raising(folders):
    api = Api()
    assert "entrée" in api.start_sort({"input_dir": ""})["error"]
    assert api.open_folder("/n/existe/pas") == {"error": "Dossier introuvable."}
