"""run_basic_pipeline() de bout en bout sur une vraie petite video, avec YOLO et
l'OCR remplaces par des doublures : option "Deplacer" et arret en cours de video.
"""
from threading import Event

import cv2
import numpy as np
import pytest

import engine


def _make_video(path, n_frames=30):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 25, (64, 64))
    for i in range(n_frames):
        writer.write(np.full((64, 64, 3), (i * 8) % 255, np.uint8))
    writer.release()


class _Boxes:
    def __init__(self, found):
        self.xyxy = [[8, 8, 40, 40]] if found else []
        self.conf = [0.9] if found else []


class _Result:
    def __init__(self, found):
        self.boxes = _Boxes(found)


class FakeYolo:
    def __init__(self, found=True, stop_after=None, stop_event=None):
        self.found = found
        self.calls = 0
        self.stop_after = stop_after
        self.stop_event = stop_event

    def __call__(self, frame, **_kw):
        self.calls += 1
        if self.stop_after is not None and self.calls >= self.stop_after:
            self.stop_event.set()
        return [_Result(self.found)]


def _fake_decide(number):
    def decide(candidates, ocr, startlist, cfg, tmp_path, debug=False):
        if number is None:
            return None, {}, {}, []
        frames = {c["frame_index"] for c in candidates}
        winner = {"text": number, "distinct_frames": len(frames), "avg_conf": 0.95,
                  "in_startlist": False, "final_score": 10.0}
        stat = {"crop": candidates[0]["crop"], "crop_frame_index": candidates[0]["frame_index"],
                "frames": frames}
        return winner, {number: stat}, {}, [winner]
    return decide


@pytest.fixture
def setup(tmp_path, monkeypatch):
    inp, out = tmp_path / "entree", tmp_path / "sortie"
    inp.mkdir()
    video = inp / "car.avi"
    _make_video(video)
    model_file = tmp_path / "fake.pt"
    model_file.write_bytes(b"")

    def run(yolo, number="12", **kwargs):
        monkeypatch.setattr(engine, "_load_yolo_and_ocr",
                            lambda *_a, **_k: (yolo, {}, None, None))
        monkeypatch.setattr(engine, "_decide_passage", _fake_decide(number))
        return engine.run_basic_pipeline(str(inp), str(out), str(model_file), **kwargs)

    return run, video, out


def test_move_single_passage(setup):
    run, video, out = setup
    run(FakeYolo(), move_video=True)
    assert not video.exists()
    assert (out / "12" / "car.avi").exists()


def test_copy_keeps_source(setup):
    run, video, out = setup
    run(FakeYolo(), move_video=False)
    assert video.exists()
    assert (out / "12" / "car.avi").exists()


def test_move_no_result(setup):
    run, video, out = setup
    run(FakeYolo(found=False), move_video=True)
    assert not video.exists()
    assert (out / engine.NO_RESULT_FOLDER / "car.avi").exists()


def test_move_illegible(setup):
    run, video, out = setup
    run(FakeYolo(), number=None, move_video=True)
    assert not video.exists()
    assert (out / engine.DOUBT_FOLDER / "_ILLISIBLE" / "car" / "car.avi").exists()


def test_stop_mid_video_writes_nothing_then_resume_classifies_once(setup):
    run, video, out = setup
    stop = Event()
    summary = run(FakeYolo(stop_after=3, stop_event=stop), move_video=True, stop_event=stop)

    assert summary["stopped"]
    assert video.exists()
    assert not (out / "12").exists()
    assert "car.avi" not in engine.load_progress(out)

    run(FakeYolo(), move_video=True, stop_event=Event())

    assert not video.exists()
    assert sorted(f.name for f in (out / "12").iterdir() if f.suffix == ".avi") == ["car.avi"]


def _fake_decide_photo(numbers, reliable=True):
    """numbers : None (illisible), "12", ou liste ["12", "47"] (2 voitures)."""
    def decide(candidates, ocr, startlist, cfg, tmp_path):
        if numbers is None:
            return []
        names = [numbers] if isinstance(numbers, str) else numbers
        return [{"number": n, "reliable": reliable, "crop": candidates[0]["crop"]} for n in names]
    return decide


@pytest.fixture
def photo_setup(tmp_path, monkeypatch):
    inp, out = tmp_path / "entree", tmp_path / "sortie"
    inp.mkdir()
    photo = inp / "IMG_0001.jpg"
    cv2.imwrite(str(photo), np.full((64, 64, 3), 128, np.uint8))
    model_file = tmp_path / "fake.pt"
    model_file.write_bytes(b"")

    def run(yolo, number="12", reliable=True, **kwargs):
        monkeypatch.setattr(engine, "_load_yolo_and_ocr",
                            lambda *_a, **_k: (yolo, {}, None, None))
        monkeypatch.setattr(engine, "_decide_photo", _fake_decide_photo(number, reliable))
        return engine.run_photo_pipeline(str(inp), str(out), str(model_file), **kwargs)

    return run, photo, out


def test_photo_reliable_is_moved_with_its_crop(photo_setup):
    run, photo, out = photo_setup
    summary = run(FakeYolo(), move_photo=True)
    assert not photo.exists()
    assert (out / "12" / "IMG_0001.jpg").exists()
    assert (out / "12" / "IMG_0001_crop.jpg").exists()
    assert (summary["success"], summary["passages_total"]) == (1, 1)


def test_photo_no_result_is_copied(photo_setup):
    run, photo, out = photo_setup
    summary = run(FakeYolo(found=False))
    assert photo.exists()
    assert (out / engine.NO_RESULT_FOLDER / "IMG_0001.jpg").exists()
    assert summary["no_ocr"] == 1


def test_photo_illegible_goes_to_its_own_folder(photo_setup):
    run, photo, out = photo_setup
    run(FakeYolo(), number=None, move_photo=True)
    assert (out / engine.DOUBT_FOLDER / "_ILLISIBLE" / "IMG_0001" / "IMG_0001.jpg").exists()


def test_resume_skips_done_media_and_counts_it(photo_setup):
    run, photo, out = photo_setup
    run(FakeYolo())
    yolo = FakeYolo()
    summary = run(yolo)
    assert yolo.calls == 0
    assert (summary["total"], summary["success"], summary["processed"]) == (1, 1, 0)


def test_photo_doubt_goes_to_doubt_folder_and_counts_as_doubt(photo_setup):
    run, photo, out = photo_setup
    summary = run(FakeYolo(), reliable=False)
    assert (out / engine.DOUBT_FOLDER / "12" / "IMG_0001.jpg").exists()
    assert (summary["success"], summary["doubt"]) == (1, 1)


def test_photo_with_two_cars_is_filed_under_both_numbers_then_moved(photo_setup):
    run, photo, out = photo_setup
    summary = run(FakeYolo(), number=["12", "47"], move_photo=True)
    assert not photo.exists()
    for n in ("12", "47"):
        assert (out / n / "IMG_0001.jpg").exists()
        assert (out / n / "IMG_0001_crop.jpg").exists()
    assert summary["passages_total"] == 2


def test_photo_crop_follows_deduplicated_name(photo_setup, tmp_path):
    """Deux IMG_0001.jpg (cartes differentes) dans le meme numero : chaque
    photo garde SON crop (avant : le 2e crop ecrasait le 1er)."""
    run, photo, out = photo_setup
    (out / "12").mkdir(parents=True)
    (out / "12" / "IMG_0001.jpg").write_bytes(b"autre carte")
    run(FakeYolo())
    assert (out / "12" / "IMG_0001_2.jpg").exists()
    assert (out / "12" / "IMG_0001_2_crop.jpg").exists()

