"""Scission d'un passage contenant plusieurs voitures (_split_numbers,
_process_passage) et rangement de toutes les voitures d'une video, lisibles
ou non (_store_video)."""
import numpy as np

import engine
from engine import (_split_numbers, _coarse_to_fine_order, _build_track,
                    _track_continuous, _merge_passages)


def _stats(**frames_by_number):
    return {n: {"frames": set(f)} for n, f in frames_by_number.items()}


def _entry(number, frames, in_startlist=False):
    return {"text": number, "distinct_frames": len(frames), "in_startlist": in_startlist}


def test_cars_following_each_other_are_split():
    stats = _stats(**{"17": [3, 6, 9, 12], "42": [30, 33, 36]})
    ranked = [_entry("17", stats["17"]["frames"]), _entry("42", stats["42"]["frames"])]
    assert [n for n, _ in _split_numbers(ranked[0], ranked, stats)] == ["17", "42"]


def test_sponsor_read_at_the_same_time_is_not_split():
    stats = _stats(**{"17": [3, 6, 9, 12, 15], "100": [6, 9, 12]})
    ranked = [_entry("17", stats["17"]["frames"]), _entry("100", stats["100"]["frames"])]
    assert [n for n, _ in _split_numbers(ranked[0], ranked, stats)] == ["17"]


def test_brief_misread_is_not_split():
    stats = _stats(**{"17": [3, 6, 9, 12], "11": [30, 33]})
    ranked = [_entry("17", stats["17"]["frames"]), _entry("11", stats["11"]["frames"])]
    assert [n for n, _ in _split_numbers(ranked[0], ranked, stats)] == ["17"]


def test_split_orders_cars_by_time_even_if_winner_is_second():
    stats = _stats(**{"42": [30, 33, 36, 39, 42], "17": [3, 6, 9]})
    ranked = [_entry("42", stats["42"]["frames"]), _entry("17", stats["17"]["frames"])]
    assert [n for n, _ in _split_numbers(ranked[0], ranked, stats)] == ["17", "42"]


def _moving(frames, x0, speed, size=40, y=300):
    """Zones d'une voiture qui traverse le champ a vitesse constante."""
    return {f: [x0 + speed * (f - frames[0]), y, x0 + speed * (f - frames[0]) + size, y + size // 2]
            for f in frames}


def _run_passage(monkeypatch, tmp_path, boxes, reads, split=True):
    """boxes : {frame: bbox} ; reads : {numero: (frames, avg_conf)}."""
    crop = np.zeros((4, 4, 3), np.uint8)
    cands = [{"frame_index": f, "crop": crop, "yolo_conf": 0.9, "sharpness": 50.0,
              "area": 16, "bbox": b} for f, b in boxes.items()]
    stats = {n: {"frames": set(fr), "crop": crop, "crop_frame_index": fr[0]}
             for n, (fr, _c) in reads.items()}
    ranked = sorted(({"text": n, "distinct_frames": len(fr), "avg_conf": c, "in_startlist": False,
                      "final_score": len(fr) * c * c} for n, (fr, c) in reads.items()),
                    key=lambda e: e["final_score"], reverse=True)
    monkeypatch.setattr(engine, "_decide_passage",
                        lambda *a, **k: (ranked[0], stats, {}, ranked))
    cfg = {"min_distinct_frames": 2, "split_passages": split}
    return engine._process_passage(cands, 3.0, None, None, cfg, tmp_path)


def test_two_cars_following_each_other_are_split(monkeypatch, tmp_path):
    """La 2e voiture reapparait a l'entree du champ : la zone suivie saute."""
    boxes = {**_moving([3, 6, 9, 12, 15], 100, 20), **_moving([18, 21, 24, 27, 30], 100, 20)}
    out = _run_passage(monkeypatch, tmp_path, boxes,
                       {"17": ([3, 6, 9, 12], 0.9), "42": ([21, 24, 27, 30], 0.9)})
    assert [(p["detected_number"], p["start_sec"], p["end_sec"]) for p in out] == [
        ("17", 1.0, 5.0), ("42", 6.0, 10.0)]
    assert len(_run_passage(monkeypatch, tmp_path, boxes,
                            {"17": ([3, 6, 9, 12], 0.9), "42": ([21, 24, 27, 30], 0.9)},
                            split=False)) == 1


def test_sun_misread_then_good_read_is_one_car(monkeypatch, tmp_path):
    """Soleil sur le pare-brise : '18' lu au debut, puis '13' bien lu. La zone
    avance sans saut -> une seule voiture, meilleure lecture gardee."""
    frames = list(range(3, 40, 3))
    out = _run_passage(monkeypatch, tmp_path, _moving(frames, 100, 20),
                       {"18": ([3, 6, 9], 0.62), "13": ([24, 27, 30, 33, 36], 0.95)})
    assert len(out) == 1
    assert out[0]["detected_number"] == "13"
    assert out[0]["absorbed"] == ["18"]
    assert (out[0]["start_sec"], out[0]["end_sec"]) == (1.0, 13.0)


def test_coarse_to_fine_order_is_a_permutation_covering_the_span_early():
    for n in range(0, 40):
        order = _coarse_to_fine_order(n)
        assert sorted(order) == list(range(n))
    order = _coarse_to_fine_order(30)
    assert {0, 29, 14} <= set(order[:3])


class _Run:
    def __init__(self, out):
        self.output_path = out
        self.no_result_dir = out / engine.NO_RESULT_FOLDER
        self.events = []

    def emit(self, t, **kw):
        self.events.append((t, kw))


def _passage(idx, start, end, number=None, reliable=False):
    p = {"passage_index": idx, "start_sec": start, "end_sec": end, "distinct_frames": 3,
         "timecode": engine.format_timecode(start), "file_stem": f"v_p{idx:02d}",
         "crop_img": np.zeros((4, 4, 3), np.uint8), "best_frame_index": None}
    if number:
        p.update(detected_number=number, reliable=reliable)
    else:
        p["illegible"] = True
    return p


def _out(**kw):
    base = {"video_output": True, "move": False, "margin": 1.0, "has_ffmpeg": True,
            "gap_seconds": 2.0, "multi_passage": True}
    base.update(kw)
    return base


def test_illegible_car_next_to_a_readable_one_is_kept(tmp_path, monkeypatch):
    """Avant : des qu'une voiture etait lue, les voitures illisibles de la
    meme video disparaissaient du resultat."""
    clips = []
    monkeypatch.setattr(engine, "extract_clip",
                        lambda src, s, d, out: clips.append(out) or open(out, "wb").close() or True)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    run = _Run(tmp_path / "out")
    status, records, number, n = engine._store_video(
        run, video, "v", [_passage(1, 10, 15, "12", True), _passage(2, 60, 65)], 100.0, _out())
    assert (status, number, n) == ("success", "12", 2)
    assert (tmp_path / "out" / "12" / "v_p01.mp4").exists()
    assert (tmp_path / "out" / engine.DOUBT_FOLDER / "_ILLISIBLE" / "v" / "v_p02.mp4").exists()
    assert video.exists()


def test_single_car_in_a_short_video_keeps_the_whole_video(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    run = _Run(tmp_path / "out")
    engine._store_video(run, video, "v", [_passage(1, 5, 15, "12", True)], 30.0, _out(move=True))
    assert (tmp_path / "out" / "12" / "v.mp4").exists()
    assert not video.exists()


def test_single_car_in_a_long_fixed_camera_video_is_clipped(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "extract_clip",
                        lambda src, s, d, out: open(out, "wb").close() or True)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    run = _Run(tmp_path / "out")
    engine._store_video(run, video, "v", [_passage(1, 3600, 3610, "12", True)], 7200.0,
                        _out(move=True))
    assert (tmp_path / "out" / "12" / "v_p01.mp4").exists()
    assert video.exists()  # plusieurs clips possibles : l'original est conserve


def test_unticked_store_videos_moves_nothing(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    run = _Run(tmp_path / "out")
    engine._store_video(run, video, "v", [_passage(1, 5, 15)], 30.0,
                        _out(video_output=False, move=True))
    engine._store_video(run, video, "v", [], 30.0, _out(video_output=False, move=True))
    assert video.exists()


# ── Suivi de trajectoire ─────────────────────────────────────────────────────
def _cands(boxes):
    return [{"frame_index": f, "bbox": b, "yolo_conf": 0.9, "area": 1} for f, b in boxes.items()]


def test_track_follows_the_car_not_a_nearby_sponsor():
    boxes = _moving([3, 6, 9], 100, 20)
    cands = _cands(boxes) + [{"frame_index": 6, "bbox": [600, 100, 700, 200],
                              "yolo_conf": 0.95, "area": 1}]
    assert [b for _f, b in _build_track(cands)] == [boxes[3], boxes[6], boxes[9]]


def test_continuous_motion_vs_jump():
    smooth = _build_track(_cands(_moving(list(range(3, 40, 3)), 100, 20)))
    assert _track_continuous(smooth, 3, 39)
    jump = _build_track(_cands({**_moving([3, 6, 9], 100, 20), **_moving([12, 15], 100, 20)}))
    assert not _track_continuous(jump, 3, 15)
    assert not _track_continuous([], 3, 15)  # rien pour juger : prudence


def test_passages_cut_by_glare_are_rejoined_with_the_better_reading():
    """Eblouissement : la detection decroche > ecart entre passages, d'ou deux
    passages ('18' puis '13'). La zone reprend la ou la voiture devait etre."""
    boxes = _moving(list(range(3, 70, 3)), 100, 10)
    first = {f: b for f, b in boxes.items() if f <= 21}
    second = {f: b for f, b in boxes.items() if f >= 36}  # 5 s sans detection
    a = {"start_sec": 1.0, "end_sec": 7.0, "detected_number": "18", "distinct_frames": 4,
         "reliable": True, "final_score": 1.5, "track": sorted(first.items())}
    b = {"start_sec": 12.0, "end_sec": 23.0, "detected_number": "13", "distinct_frames": 6,
         "reliable": True, "final_score": 5.4, "track": sorted(second.items())}
    fused = _merge_passages([a, b], passage_gap_seconds=2.0)
    assert [p["detected_number"] for p in fused] == ["13"]
    assert fused[0]["absorbed"] == ["18"]
    assert (fused[0]["start_sec"], fused[0]["end_sec"]) == (1.0, 23.0)


def test_next_car_after_a_short_gap_is_not_rejoined():
    first = _moving([3, 6, 9, 12], 100, 30)
    second = _moving([30, 33, 36], 100, 30)  # repart de l'entree du champ
    a = {"start_sec": 1.0, "end_sec": 4.0, "detected_number": "17", "distinct_frames": 4,
         "reliable": True, "final_score": 3.0, "track": sorted(first.items())}
    b = {"start_sec": 10.0, "end_sec": 12.0, "detected_number": "42", "distinct_frames": 3,
         "reliable": True, "final_score": 2.5, "track": sorted(second.items())}
    assert [p["detected_number"] for p in _merge_passages([a, b], 2.0)] == ["17", "42"]
