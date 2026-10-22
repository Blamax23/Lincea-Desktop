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
    monkeypatch.setattr(sort_job, "KeepAwake", lambda: type("K", (), {"start": lambda s: None, "stop": lambda s: None})())
    seen = {}

    def fake_build(items, metadata, out_path, model_path, margin, intro_max, on_event, stop_event, mode):
        seen.update(items=[i["path"] for i in items], meta=metadata, out=out_path, margin=margin, mode=mode)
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
    assert seen["margin"] == 1.5 and seen["mode"] == "compact"
    assert [e["type"] for e in events] == ["auto_done", "all_done"]


def test_montage_refuses_missing_clips(sorted_out):
    with pytest.raises(ValueError, match="introuvable"):
        montage_job.start_montage([str(sorted_out / "absent.MP4")], {}, "x.mp4", 2, 7)


def test_saved_montage_settings_merge_with_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(sort_job, "SETTINGS_FILE", tmp_path / "r.json")
    s = sort_job.load_settings()
    s["montage"] = {"rallye": "Mont-Blanc"}
    sort_job.save_settings(s)
    again = sort_job.load_settings()["montage"]
    assert again["rallye"] == "Mont-Blanc" and again["margin"] == "2"
