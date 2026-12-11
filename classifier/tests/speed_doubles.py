"""Doublures de YOLO et de la decision, importables par les processus fils du
tri en parallele (un monkeypatch du processus de test ne les atteint pas)."""
import os

import cv2
import numpy as np

import engine


def make_video(path, n_frames=30, shade=0):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 25, (64, 64))
    for i in range(n_frames):
        writer.write(np.full((64, 64, 3), (shade + i * 4) % 255, np.uint8))
    writer.release()


class _Boxes:
    xyxy = [[8, 8, 40, 40]]
    conf = [0.9]


class _Result:
    boxes = _Boxes()


class FakeYolo:
    def __call__(self, frame, **_kw):
        return [_Result()]


def fake_decide(candidates, ocr, startlist, cfg, tmp_path, debug=False):
    """Le « numero » dit quelle video a ete lue : niveau de gris de la 1re image."""
    number = str(1 + int(candidates[0]["crop"].mean()) // 40)
    frames = {c["frame_index"] for c in candidates}
    winner = {"text": number, "distinct_frames": len(frames), "avg_conf": 0.95,
              "in_startlist": False, "final_score": 10.0}
    stat = {"crop": candidates[0]["crop"], "crop_frame_index": candidates[0]["frame_index"],
            "frames": frames}
    return winner, {number: stat}, {}, [winner]


def fake_load(*_a, **_k):
    engine._decide_passage = fake_decide      # vaut dans le processus qui charge
    return FakeYolo(), {}, None, None


def crashing_load(*_a, **_k):
    """Charge normalement dans le processus principal, plante dans un fils."""
    if os.getpid() != int(os.environ["TEST_PARENT_PID"]):
        os._exit(3)
    return fake_load()
