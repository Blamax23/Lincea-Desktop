"""Acceleration du tri : seules les images analysees sont converties, OCR par
ONNX Runtime avec repli sur Paddle, et plusieurs videos a la fois. Aucun de ces
trois points ne doit changer le resultat du tri."""
import os
from threading import Event

import cv2
import pytest

import engine
import sort_workers
from speed_doubles import crashing_load, fake_decide, fake_load, make_video


@pytest.fixture
def folder(tmp_path, monkeypatch):
    inp = tmp_path / "entree"
    inp.mkdir()
    for i in range(5):
        make_video(inp / f"car{i}.avi", shade=i * 40)
    model = tmp_path / "fake.pt"
    model.write_bytes(b"")
    monkeypatch.setattr(engine, "_load_yolo_and_ocr", fake_load)
    monkeypatch.setattr(engine, "_decide_passage", fake_decide)

    def run(name, workers, **kw):
        monkeypatch.setenv("RALLYE_WORKERS", str(workers))
        events = []
        out = tmp_path / name
        summary = engine.run_basic_pipeline(str(inp), str(out), str(model), on_event=events.append, **kw)
        return out, events, summary

    return run


def tree(out):
    return sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file() and p.suffix == ".avi")


# ── Images ───────────────────────────────────────────────────────────────────
def test_only_the_analysed_frames_are_converted(folder, monkeypatch):
    calls = {"grab": 0, "retrieve": 0, "read": 0}
    real = cv2.VideoCapture

    class Counting:
        def __init__(self, *a):
            self.cap = real(*a)

        def __getattr__(self, name):
            attr = getattr(self.cap, name)
            if name not in calls:
                return attr

            def counted(*a):
                calls[name] += 1
                return attr(*a)
            return counted

    monkeypatch.setattr(engine.cv2, "VideoCapture", Counting)
    folder("sortie", 1, frame_step=3, video_output=False)
    assert calls["read"] == 5                         # seulement l'image complete rangee avec le passage
    assert calls["grab"] == 5 * 31                    # chaque image + la fin du fichier
    assert calls["retrieve"] == 5 * 10                # 1 image sur 3, les seules utilisees


# ── Plusieurs videos a la fois ───────────────────────────────────────────────
def test_parallel_sort_gives_the_same_result(folder):
    seq, _, a = folder("une", 1)
    par, events, b = folder("deux", 2)
    assert tree(par) == tree(seq) and len(tree(seq)) == 5
    assert {k: a[k] for k in ("total", "success", "doubt", "no_ocr", "errors", "processed")} == \
           {k: b[k] for k in ("total", "success", "doubt", "no_ocr", "errors", "processed")}
    assert any("2 vidéos à la fois" in e.get("message", "") for e in events)
    # la barre de progression ne recule jamais
    done = [e["index"] for e in events if e["type"] == "video_done"]
    started = [e["index"] for e in events if e["type"] == "video_start"]
    assert done == [1, 2, 3, 4, 5] and started == [1, 2, 3, 4, 5]


def test_parallel_sort_resumes(folder):
    folder("sortie", 2)
    _, events, summary = folder("sortie", 2)
    assert summary["processed"] == 0 and summary["success"] == 5
    assert all(e["skipped"] for e in events if e["type"] == "video_done")


def test_parallel_sort_stops_and_keeps_nothing_half_done(folder):
    stop = Event()
    stop.set()
    out, events, summary = folder("sortie", 2, stop_event=stop)
    assert summary["stopped"] and summary["processed"] == 0 and tree(out) == []


def test_a_dead_worker_does_not_lose_the_sort(folder, monkeypatch):
    monkeypatch.setenv("TEST_PARENT_PID", str(os.getpid()))
    monkeypatch.setattr(engine, "_load_yolo_and_ocr", crashing_load)
    out, events, summary = folder("sortie", 2)
    assert summary["success"] == 5 and len(tree(out)) == 5
    assert any("une à la fois" in e.get("message", "") for e in events)


@pytest.mark.parametrize("videos, cores, ram_gb, expected", [
    (20, 14, 24, 2), (20, 8, 16, 2), (1, 14, 24, 1), (20, 4, 16, 1), (20, 14, 8, 1), (20, 14, None, 1)])
def test_worker_count_follows_the_machine(monkeypatch, videos, cores, ram_gb, expected):
    monkeypatch.delenv("RALLYE_WORKERS", raising=False)
    monkeypatch.setattr(sort_workers.os, "cpu_count", lambda: cores)
    monkeypatch.setattr(sort_workers, "total_ram_gb", lambda: ram_gb)
    assert sort_workers.worker_count(videos) == expected


# ── OCR par ONNX Runtime ─────────────────────────────────────────────────────
class FakeOcr:
    fail_onnx = False

    def __init__(self, **kw):
        if FakeOcr.fail_onnx and kw.get("engine") == "onnxruntime":
            raise RuntimeError("pas de modele ONNX")
        self.kw = kw


@pytest.fixture
def ocr(monkeypatch):
    import paddleocr
    monkeypatch.setattr(engine, "PaddleOCR", FakeOcr)
    monkeypatch.setattr(paddleocr, "TextRecognition", FakeOcr)
    monkeypatch.setattr(engine, "_onnx_available", lambda: True)
    monkeypatch.delenv("RALLYE_OCR_ENGINE", raising=False)
    FakeOcr.fail_onnx = False

    def load():
        cfg, messages = {"recognition_only": True}, []
        loaded = engine._load_ocr("server", True, cfg, lambda t, **kw: messages.append(kw.get("message", "")))
        return loaded, cfg, messages

    return load


def test_ocr_runs_on_onnx_runtime(ocr):
    loaded, cfg, messages = ocr()
    assert loaded.kw["engine"] == "onnxruntime" and cfg["rec_predictor"].kw["engine"] == "onnxruntime"
    assert loaded.kw["text_recognition_model_name"] == "PP-OCRv5_server_rec"
    assert cfg["_moteur_ocr"] == "onnxruntime"


def test_ocr_falls_back_to_paddle_when_onnx_fails(ocr):
    FakeOcr.fail_onnx = True
    loaded, cfg, messages = ocr()
    assert "engine" not in loaded.kw and "engine" not in cfg["rec_predictor"].kw
    assert cfg["_moteur_ocr"] == "paddle"
    assert any("ONNX indisponible" in m for m in messages)


def test_ocr_stays_on_paddle_without_onnxruntime(ocr, monkeypatch):
    monkeypatch.setattr(engine, "_onnx_available", lambda: False)
    loaded, cfg, _ = ocr()
    assert "engine" not in loaded.kw and cfg["_moteur_ocr"] == "paddle"
