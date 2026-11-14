"""Moteur de montage de Lincea Desktop : fenetres reprises du tri, detection
allegee, encodeur materiel avec retour a x264. Videos reelles (ffmpeg) : un
fond noir ou un rectangle blanc (la « voiture ») passe de 3 a 6 s, en 50 i/s
comme les rushes de rallye."""
import json
import subprocess
import sys
import threading
import types

import pytest

from fftools import FFMPEG
from lincea_desktop import montage_engine as me


class FakeModel:
    """YOLO de test : « detecte » une voiture quand l'image n'est pas noire."""
    def __init__(self):
        self.calls = 0
        self.sizes = set()

    def __call__(self, frame, verbose=False, imgsz=None, conf=None):
        self.calls += 1
        self.sizes.add(frame.shape[:2])
        boxes = [1] if frame.mean() > 8 else []
        return [types.SimpleNamespace(boxes=boxes)]


def make_video(path, seconds=10, car=(3, 6), audio=True, size="1280x720", fps=50, flash=None,
               volume=1.0, bframes=False):
    """`flash` : (debut, fin) d'une breve reapparition (voiture qui s'eloigne) ;
    `volume` : niveau du son ; `bframes` : encodage avec images B."""
    cmd = [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=black:s={size}:r={fps}:d={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds},volume={volume}"]
    # Petite mire animee dans un coin : chaque image est unique (copie verifiable
    # a l'octet), sans assez de lumiere pour declencher le faux YOLO.
    cmd += ["-f", "lavfi", "-i", f"testsrc2=s=96x54:r={fps}:d={seconds}"]
    mire = 2 if audio else 1
    vf = f"[0:v][{mire}:v]overlay=8:8,drawbox=x=300:y=200:w=400:h=250:color=white:t=fill:enable='between(t,{car[0]},{car[1]})'"
    if flash:
        vf += f",drawbox=x=300:y=200:w=400:h=250:color=white:t=fill:enable='between(t,{flash[0]},{flash[1]})'"
    vf += "[v]"
    cmd += ["-filter_complex", vf, "-map", "[v]"] + (["-map", "1:a"] if audio else []) + [
            "-c:v", "libx264", "-preset", "ultrafast", "-g", "50"] + (["-preset", "medium", "-bf", "2"] if bframes else [])
    cmd += ["-c:a", "aac", "-shortest"] if audio else []
    subprocess.run(cmd + [str(path)], check=True)
    return path


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    return make_video(tmp_path_factory.mktemp("v") / "C0001.MP4")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(me, "MEASURES_DIR", tmp_path / "mesures")
    monkeypatch.setenv("LINCEA_ENCODER", "libx264")
    me._progress_cache.clear()


def write_progress(root, records):
    (root / "_PROGRESS.json").write_text(json.dumps(records), encoding="utf-8")


def rec(root, src, number, start, end, clip_name=None, folder=None):
    folder = folder or str(root / number)
    return {src: {"status": "success", "passages": [{
        "number": number, "reliable": True, "timecode": "00h00m03s", "start_sec": start,
        "end_sec": end, "folder": folder, "clip": f"{folder}/{clip_name or src.split('/')[-1]}"}]}}


# ── 1. Fenetre reprise du tri ────────────────────────────────────────────────
def test_window_of_a_whole_video_comes_from_the_sort(tmp_path):
    (tmp_path / "12").mkdir()
    clip = tmp_path / "12" / "C0001.MP4"
    clip.write_bytes(b"x")
    write_progress(tmp_path, rec(tmp_path, "C0001.MP4", "12", 3.04, 6.1))
    assert me.sort_window(clip, 10.0) == (3.04, 6.1)


def test_window_follows_a_file_moved_in_verifier(tmp_path):
    (tmp_path / "21").mkdir()
    clip = tmp_path / "21" / "C0001.MP4"            # trie en « 12 » a verifier, range en 21
    clip.write_bytes(b"x")
    write_progress(tmp_path, rec(tmp_path, "C0001.MP4", "12", 3.0, 6.0,
                                 folder=str(tmp_path / "_A_VERIFIER" / "12")))
    assert me.sort_window(clip, 10.0) == (3.0, 6.0)


def test_window_found_from_the_doubt_folder(tmp_path):
    d = tmp_path / "_A_VERIFIER" / "12"
    d.mkdir(parents=True)
    (d / "C0001.MP4").write_bytes(b"x")
    write_progress(tmp_path, rec(tmp_path, "C0001.MP4", "12", 1.0, 2.0, folder=str(d)))
    assert me.sort_window(d / "C0001.MP4", 10.0) == (1.0, 2.0)


def test_cut_clip_is_not_trusted(tmp_path):
    (tmp_path / "12").mkdir()
    clip = tmp_path / "12" / "C0001_p02_00h01m10s.MP4"
    clip.write_bytes(b"x")
    write_progress(tmp_path, rec(tmp_path, "C0001.MP4", "12", 70.0, 76.0, clip_name=clip.name))
    assert me.sort_window(clip, 16.0) is None


def test_homonyms_are_told_apart_by_folder_or_left_to_detection(tmp_path):
    for n in ("12", "47"):
        (tmp_path / n).mkdir()
        (tmp_path / n / "C0001.MP4").write_bytes(b"x")
    write_progress(tmp_path, {**rec(tmp_path, "carte1/C0001.MP4", "12", 1.0, 2.0),
                              **rec(tmp_path, "carte2/C0001.MP4", "47", 4.0, 5.0)})
    assert me.sort_window(tmp_path / "47" / "C0001.MP4", 10.0) == (4.0, 5.0)
    (tmp_path / "88").mkdir()
    (tmp_path / "88" / "C0001.MP4").write_bytes(b"x")          # ni 12 ni 47 : ambigu
    assert me.sort_window(tmp_path / "88" / "C0001.MP4", 10.0) is None


@pytest.mark.parametrize("duration,progress", [
    (5.0, "ok"),            # le passage finirait apres la fin du fichier : ce n'est plus le meme
    (10.0, "absent"),
    (10.0, "illisible"),
])
def test_no_window_when_the_sort_cannot_be_trusted(tmp_path, duration, progress):
    (tmp_path / "12").mkdir()
    clip = tmp_path / "12" / "C0001.MP4"
    clip.write_bytes(b"x")
    if progress == "ok":
        write_progress(tmp_path, rec(tmp_path, "C0001.MP4", "12", 3.0, 8.0))
    elif progress == "illisible":
        (tmp_path / "_PROGRESS.json").write_text("{pas du json")
    assert me.sort_window(clip, duration) is None


# ── 2. Detection allegee ─────────────────────────────────────────────────────
def test_light_detection_is_precise_and_cheaper(video):
    model = FakeModel()
    arrival, leave = me.detect_window(video, model, me.probe(video))
    assert abs(arrival - 3.0) <= 1 / 16 + 0.01 and abs(leave - 6.0) <= 1 / 16 + 0.01
    # 40 au balayage + 2 s d'affinage de chaque cote (ancien moteur : 167, en 1280 px)
    assert model.calls <= 110
    assert model.sizes == {(360, 640)}                # images reduites a 640 px


def test_intermittent_departure_is_not_cut(tmp_path):
    """Voiture qui s'eloigne : revue 0,1 s a 7,55 s, entre deux images du balayage."""
    clip = make_video(tmp_path / "loin.MP4", flash=(7.55, 7.65))
    model = FakeModel()
    arrival, leave = me.detect_window(clip, model, me.probe(clip))
    assert abs(leave - 7.6) <= 0.07 and abs(arrival - 3.0) <= 0.07


def test_detection_stops_when_asked(video):
    stop = threading.Event()
    stop.set()
    model = FakeModel()
    assert me.detect_window(video, model, me.probe(video), stop) == (None, None)
    assert model.calls == 0


def test_probe(video, tmp_path):
    info = me.probe(video)
    assert info["width"] == 1280 and info["height"] == 720 and info["audio"]
    assert 9.9 <= info["duration"] <= 10.1
    (tmp_path / "x.mp4").write_bytes(b"pas une video")
    assert me.probe(tmp_path / "x.mp4") == {}


# ── 3. Encodeur ──────────────────────────────────────────────────────────────
def test_forced_software_encoder():
    assert me.pick_encoder() == "libx264"


def test_unusable_hardware_encoder_falls_back_to_x264(monkeypatch):
    monkeypatch.delenv("LINCEA_ENCODER")
    monkeypatch.setitem(me.HW_CANDIDATES, sys.platform if sys.platform != "win32" else "win32",
                        ["h264_inexistant", "libx264rgb_pas_materiel"])
    assert me.pick_encoder(refresh=True) == "libx264"


def test_hardware_encoder_of_this_machine_really_encodes(monkeypatch, tmp_path, video):
    monkeypatch.delenv("LINCEA_ENCODER")
    enc = me.pick_encoder(refresh=True)
    out = tmp_path / "seg.mp4"
    assert me.encode_part(video, 2.0, 4.0, me.probe(video), out, compact=True, enc=enc)
    assert 1.9 <= me.probe(out)["duration"] <= 2.2


# ── Montage complet ──────────────────────────────────────────────────────────
@pytest.fixture
def no_yolo(monkeypatch):
    """Echoue si le montage charge YOLO."""
    fake = types.ModuleType("ultralytics")

    def boom(*_a, **_k):
        raise AssertionError("YOLO ne devait pas etre charge")
    fake.YOLO = boom
    monkeypatch.setitem(sys.modules, "ultralytics", fake)


@pytest.fixture
def fake_yolo(monkeypatch):
    model = FakeModel()
    fake = types.ModuleType("ultralytics")
    fake.YOLO = lambda _path: model
    monkeypatch.setitem(sys.modules, "ultralytics", fake)
    return model


def sorted_folder(tmp_path, video, names=("C0001.MP4", "C0002.MP4")):
    root = tmp_path / "sortie"
    (root / "12").mkdir(parents=True)
    records = {}
    for n in names:
        (root / "12" / n).write_bytes(video.read_bytes())
        records.update(rec(root, n, "12", 3.0, 6.0))
    write_progress(root, records)
    return root


def run_montage(clips, out, model="apex.pt", mode="compact", metadata=None, **kw):
    events = []
    kw.setdefault("intro_max", 3.0)      # presentation = duree exacte : 3 s = l'arrivee de la voiture dans les clips de test
    ok = me.build_auto_montage([{"path": str(c)} for c in clips], metadata or {"rallye": "Mont-Blanc", "pilote": "A"},
                               str(out), model, on_event=events.append, mode=mode, **kw)
    return ok, events


def test_montage_from_a_sort_needs_no_detection(tmp_path, video, no_yolo):
    root = sorted_folder(tmp_path, video)
    out = root / "_MONTAGES" / "12.mp4"
    ok, events = run_montage(sorted((root / "12").glob("*.MP4")), out)
    assert ok and events[-1]["type"] == "auto_step" and events[-2] == {"type": "auto_done", "output": str(out), "ok": True}
    # clip 1 : intro de 3 s jusqu'a l'arrivee, puis jusqu'a 6 + 2 s ; clip 2 : 1 -> 8 s ;
    # moins 0,5 s : les deux clips se recouvrent le temps du fondu enchaine
    assert 14.3 <= me.probe(out)["duration"] <= 14.8
    info = me.probe(out)
    assert (info["width"], info["height"]) == (1920, 1080) and info["audio"]
    m = json.loads(next(me.MEASURES_DIR.glob("*.json")).read_text())
    assert m["parametres"]["fenetres_tri"] == 2 and m["parametres"]["detections"] == 0
    assert m["parametres"]["encodeur"] == "libx264" and "apex" not in m["etapes_s"]
    assert any("passage repris du tri" in e.get("message", "") for e in events)


def test_clip_outside_a_sort_is_detected(tmp_path, video, fake_yolo):
    other = tmp_path / "rushes"
    other.mkdir()
    clip = make_video(other / "VID.mp4", car=(4, 7), audio=False, size="1920x1080")
    ok, events = run_montage([clip], tmp_path / "film.mp4")
    assert ok
    # intro de 3 s avant l'arrivee (4 s) : debut a 1 s, puis jusqu'a ~7 + 2 s
    assert 7.6 <= me.probe(tmp_path / "film.mp4")["duration"] <= 8.4
    assert me.probe(tmp_path / "film.mp4")["audio"]          # silence ajoute
    assert fake_yolo.calls <= 110                             # ancien moteur : 167


def test_hardware_failure_mid_montage_redoes_everything_in_x264(tmp_path, video, no_yolo, monkeypatch):
    root = sorted_folder(tmp_path, video)
    monkeypatch.setattr(me, "pick_encoder", lambda refresh=False: "h264_casse")
    real = me.encoder_args
    monkeypatch.setattr(me, "encoder_args",
                        lambda enc: ["-c:v", "h264_inexistant"] if enc == "h264_casse" else real(enc))
    out = tmp_path / "film.mp4"
    ok, events = run_montage(sorted((root / "12").glob("*.MP4")), out)
    assert ok and 14.3 <= me.probe(out)["duration"] <= 14.8
    assert any("encodage logiciel" in e.get("message", "") for e in events)
    m = json.loads(next(me.MEASURES_DIR.glob("*.json")).read_text())
    assert m["parametres"]["encodeur"] == "libx264"


def test_stop_before_start(tmp_path, video, no_yolo):
    root = sorted_folder(tmp_path, video)
    stop = threading.Event()
    stop.set()
    ok, events = run_montage(sorted((root / "12").glob("*.MP4")), tmp_path / "f.mp4", stop_event=stop)
    assert not ok and {"type": "auto_stopped"} in events
    assert not (tmp_path / "f.mp4").exists()


# ── Mode rapide : copie sans reencodage ──────────────────────────────────────
def frame_md5s(path, t, n=1):
    """Empreintes des n images decodees a partir de l'instant t."""
    res = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", str(n),
                          "-map", "0:v:0", "-f", "framemd5", "-"], capture_output=True, text=True, check=True)
    return [l.split(",")[-1].strip() for l in res.stdout.splitlines() if not l.startswith("#")]


def copied_from(film, t_film, src, t_src):
    """L'image du film a t_film est-elle, A L'OCTET PRES, une image de la source
    autour de t_src (± 0,15 s : chaque raccord de clips decale d'environ 2
    images) ? Vrai seulement si elle a ete copiee, jamais si reencodee."""
    return frame_md5s(film, t_film)[0] in frame_md5s(src, t_src - 0.15, 16)


def test_keyframes(video):
    assert me.keyframes(video)[:4] == [0.0, 1.0, 2.0, 3.0]          # -g 50 a 50 i/s


@pytest.mark.parametrize("change,reason", [
    ({}, ""),
    ({"width": 1920}, "formats différents (width)"),
    ({"fps": "25/1"}, "formats différents (fps)"),
    ({"codec": "hevc"}, "H.264 requis"),
    ({"pix_fmt": "yuv422p10le"}, "non géré"),
])
def test_fast_mode_needs_identical_h264_clips(video, change, reason):
    a = me.probe(video)
    b = {**a, **change}
    infos = [b, a] if change.get("codec") or change.get("pix_fmt") else [a, b]
    got = me.fast_compatible(infos)
    assert (reason in got) if reason else got == ""


def test_fast_montage_copies_the_camera_video(tmp_path, video, no_yolo):
    root = sorted_folder(tmp_path, video)
    out = tmp_path / "film.mp4"
    ok, events = run_montage(sorted((root / "12").glob("*.MP4")), out, mode="rapide")
    assert ok
    info = me.probe(out)
    # format de la camera conserve (pas de 1080p 50)
    assert (info["width"], info["height"], info["fps"], info["codec"]) == (1280, 720, "50/1", "h264")
    # clip 1 : carte encodee [0 ; 3[ puis copie [3 ; 8] ; clip 2 : copie depuis l'image cle 1 s -> 8 s
    assert 14.8 <= info["duration"] <= 15.3 and info["audio"]
    assert me.decodes_cleanly(out)
    # apres la carte : images IDENTIQUES a la camera (copiees, pas reencodees)
    assert copied_from(out, 4.5, video, 4.5)                          # clip 1, apres la carte
    assert copied_from(out, 8.0 + 2.5, video, 1.0 + 2.5)              # clip 2
    assert not copied_from(out, 1.0, video, 1.0)                      # sous la carte : encode
    m = json.loads(next(me.MEASURES_DIR.glob("*.json")).read_text())
    assert m["parametres"]["mode"] == "rapide" and m["parametres"]["encodeur"] is None
    assert "ffmpeg_segments" not in m["etapes_s"] and m["compteurs"]["secondes_copiees"] > 0
    assert any("vidéo copiée" in e.get("message", "") for e in events)


def test_fast_montage_adds_silence_to_a_mute_camera(tmp_path, no_yolo):
    root = tmp_path / "sortie"
    (root / "12").mkdir(parents=True)
    make_video(root / "12" / "C0001.MP4", audio=False)
    write_progress(root, rec(root, "C0001.MP4", "12", 3.0, 6.0))
    out = tmp_path / "film.mp4"
    ok, _ = run_montage([root / "12" / "C0001.MP4"], out, mode="rapide")
    assert ok and me.probe(out)["audio"] and me.decodes_cleanly(out)


def test_mixed_cameras_fall_back_to_compact(tmp_path, video, no_yolo):
    root = sorted_folder(tmp_path, video, names=("C0001.MP4",))
    make_video(root / "12" / "C0002.MP4", size="1920x1080")
    write_progress(root, {**rec(root, "C0001.MP4", "12", 3.0, 6.0), **rec(root, "C0002.MP4", "12", 3.0, 6.0)})
    out = tmp_path / "film.mp4"
    ok, events = run_montage([root / "12" / "C0001.MP4", root / "12" / "C0002.MP4"], out, mode="rapide")
    assert ok and (me.probe(out)["width"], me.probe(out)["fps"]) == (1920, "50/1")
    assert any("formats différents" in e.get("message", "") for e in events)


@pytest.mark.parametrize("broken", ["copy_part", "encode_part_camera", "decodes_cleanly"])
def test_fast_failure_falls_back_to_compact(tmp_path, video, no_yolo, monkeypatch, broken):
    root = sorted_folder(tmp_path, video)
    if broken == "encode_part_camera":   # seul l'encodage au format camera echoue
        real = me.encode_part
        monkeypatch.setattr(me, "encode_part", lambda *a, **k: k["compact"] and real(*a, **k))
    else:
        monkeypatch.setattr(me, broken, lambda *a, **k: False)
    out = tmp_path / "film.mp4"
    ok, events = run_montage(sorted((root / "12").glob("*.MP4")), out, mode="rapide")
    assert ok and me.probe(out)["width"] == 1920
    assert any("passage en mode compact" in e.get("message", "") for e in events)
    m = json.loads(next(me.MEASURES_DIR.glob("*.json")).read_text())
    assert m["parametres"]["mode"] == "compact" and m["parametres"]["mode_demande"] == "rapide"


# ── 2 bis. Suivi de la voiture ───────────────────────────────────────────────
class FakeCarModel:
    """YOLO « voiture » de test : la boite englobante des pixels clairs."""
    def __init__(self, extra=None):
        self.calls = 0
        self.extra = extra or {}       # {(debut, fin): boite} : voiture parasite, non suivie

    def __call__(self, frame, verbose=False, imgsz=None, conf=None, classes=None):
        import numpy as np
        self.calls += 1
        assert classes == [2, 5, 7]     # voiture, bus, camion seulement
        gray = frame.mean(axis=2)
        gray[:60, :110] = 0              # la mire du coin n'est pas une voiture
        ys, xs = np.where(gray > 128)
        boxes = [[xs.min(), ys.min(), xs.max(), ys.max()]] if len(xs) > 200 else []
        return [_Res(boxes)]


class _Res:
    def __init__(self, boxes):
        import numpy as np
        self.boxes = _Boxes(np.array(boxes, dtype=float).reshape(-1, 4))


class _Boxes:
    def __init__(self, xyxy):
        self.xyxy = xyxy

    def __len__(self):
        return len(self.xyxy)


def test_car_window_covers_the_whole_presence_of_the_car(video):
    """Le numero n'est lu que de 4,0 a 5,0 s ; la voiture est a l'image de 3 a 6 s."""
    info = me.probe(video)
    first, last = me.car_extent(video, info, FakeCarModel(), 4.0, 5.0)
    assert abs(first - 3.0) <= 0.3 and abs(last - 6.0) <= 0.3


def test_car_window_is_never_narrower_than_the_plate_window(video):
    info = me.probe(video)
    # Le numero est « lu » de 2 a 8 s : la voiture, elle, n'est visible que de 3 a 6 s.
    first, last = me.car_extent(video, info, FakeCarModel(), 2.0, 8.0)
    assert first <= 2.0 and last >= 8.0


def test_car_window_unchanged_when_no_car_is_found(tmp_path):
    clip = make_video(tmp_path / "vide.MP4", car=(20, 21))     # jamais de voiture
    assert me.car_extent(clip, me.probe(clip), FakeCarModel(), 4.0, 5.0) == (4.0, 5.0)


def test_car_window_stops_at_a_gap_longer_than_the_tolerance(tmp_path):
    """Une autre voiture 3 s apres (plus de CAR_GAP sans voiture) n'est pas suivie."""
    clip = make_video(tmp_path / "deux.MP4", seconds=14, car=(3, 6), flash=(10, 12))
    first, last = me.car_extent(clip, me.probe(clip), FakeCarModel(), 4.0, 5.0)
    assert abs(last - 6.0) <= 0.3


def test_car_window_stops_when_asked(video):
    stop = threading.Event()
    stop.set()
    model = FakeCarModel()
    assert me.car_extent(video, me.probe(video), model, 4.0, 5.0, stop) == (4.0, 5.0)


def test_passage_widens_the_sort_window_and_says_so(tmp_path):
    (tmp_path / "12").mkdir()
    clip = make_video(tmp_path / "12" / "C0001.MP4")
    write_progress(tmp_path, rec(tmp_path, "C0001.MP4", "12", 4.0, 5.0))
    info = me.probe(clip)
    arrival, leave, how = me.passage(clip, info, lambda: None, None, lambda: FakeCarModel())
    assert how == "tri + voiture" and abs(arrival - 3.0) <= 0.3 and abs(leave - 6.0) <= 0.3
    # Sans l'option : fenetre du tri, inchangee.
    assert me.passage(clip, info, lambda: None) == (4.0, 5.0, "tri")


def test_passage_falls_back_to_the_number_window_if_the_car_model_breaks(tmp_path):
    (tmp_path / "12").mkdir()
    clip = make_video(tmp_path / "12" / "C0001.MP4")
    write_progress(tmp_path, rec(tmp_path, "C0001.MP4", "12", 4.0, 5.0))

    def broken():
        raise RuntimeError("modele illisible")
    assert me.passage(clip, me.probe(clip), lambda: None, None, broken) == (4.0, 5.0, "tri")


def test_montage_with_car_tracking_is_longer_and_records_it(tmp_path, monkeypatch):
    """Montage complet : la voiture sort a 6 s, le numero n'est lu que jusqu'a 5 s : avec le suivi,
    le clip (1er : il garde son debut sous la carte) finit a ~7 s au lieu de ~6 s (marge 1 s)."""
    (tmp_path / "12").mkdir()
    clip = make_video(tmp_path / "12" / "C0001.MP4")
    write_progress(tmp_path, rec(tmp_path, "C0001.MP4", "12", 4.0, 5.0))
    monkeypatch.setattr(me, "_lazy_yolo", lambda path: (lambda: FakeCarModel()))
    events = []
    out_wide = tmp_path / "large.mp4"
    out_plain = tmp_path / "simple.mp4"
    items = [{"path": str(clip)}]
    assert me.build_auto_montage(items, {"rallye": "R"}, str(out_wide), "apex.pt", margin_before=1.0,
                                 margin_after=1.0, on_event=events.append, mode="compact",
                                 car_model_path="car.pt")
    assert me.build_auto_montage(items, {"rallye": "R"}, str(out_plain), "apex.pt", margin_before=1.0,
                                 margin_after=1.0, mode="compact")
    assert any("élargi à la voiture" in (e.get("message") or "") for e in events)
    assert me.probe(out_wide)["duration"] > me.probe(out_plain)["duration"] + 0.5
    measures = list((tmp_path / "mesures").glob("*.json"))
    assert any('"suivi_voiture": true' in m.read_text(encoding="utf-8") for m in measures)


def test_presentation_lasts_exactly_the_set_length_before_the_arrival():
    # arrivee a 10 s : le clip commence 4 s avant et la carte dure 4 s, pas moins
    assert me.auto_cut(1, 10.0, 15.0, 30.0, 2.0, 2.0, 4.0) == (6.0, 17.0, 4.0)
    # arrivee a 2 s : le clip part de 0 mais la carte dure quand meme 4 s (elle ne cache pas la voiture)
    assert me.auto_cut(1, 2.0, 8.0, 30.0, 2.0, 2.0, 4.0) == (0.0, 10.0, 4.0)
    # sans passage detecte : 4 s de carte sur le debut du clip
    assert me.auto_cut(1, None, None, 30.0, 2.0, 2.0, 4.0) == (0.0, 30.0, 4.0)
    # les clips suivants n'ont pas de carte
    assert me.auto_cut(2, 10.0, 15.0, 30.0, 2.0, 2.0, 4.0) == (8.0, 17.0, 0.0)
