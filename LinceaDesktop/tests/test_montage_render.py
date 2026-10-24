"""Rendu du montage : images regulieres (pas d'accroc aux raccords), son
continu et egalise, fondus, carte, marges avant / apres, coupes a la main.
Videos reelles generees par ffmpeg (voir test_montage_engine.make_video)."""
import json
import re
import subprocess

import pytest
from PIL import Image, ImageStat

from fftools import FFMPEG, FFPROBE
from lincea_desktop import card, engine_path, montage_engine as me
import test_montage_engine as tme
from test_montage_engine import make_video, rec, run_montage, sorted_folder, write_progress

# Fixtures partagees avec test_montage_engine (videos reelles, YOLO interdit / factice).
no_yolo, fake_yolo, video = tme.no_yolo, tme.fake_yolo, tme.video


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(me, "MEASURES_DIR", tmp_path / "mesures")
    monkeypatch.setenv("LINCEA_ENCODER", "libx264")
    me._progress_cache.clear()


def frame_steps(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout
    pts = sorted(float(x) for x in out.split())
    return {round(b - a, 4) for a, b in zip(pts, pts[1:])}


def stream_duration(path, kind):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", kind, "-show_entries", "stream=duration",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout
    return float(out.strip())


def loudness(path, start=None, duration=None):
    cmd = [FFMPEG, "-nostats"] + (["-ss", str(start), "-t", str(duration)] if start is not None else [])
    err = subprocess.run(cmd + ["-i", str(path), "-map", "0:a", "-af", "ebur128", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", err)[-1])


def luma(path, t, tmp):
    """Luminosite de la mire animee (coin haut gauche) : le fond est noir, seule
    la mire montre si un fondu assombrit l'image."""
    img = tmp / "f.png"
    w = me.probe(path)["width"]
    crop = "crop=96:54:8:8" if w == 1280 else "crop=144:81:12:12"     # compact : 1280 -> 1920
    subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1",
                    "-vf", crop, str(img)], check=True)
    return ImageStat.Stat(Image.open(img).convert("L")).mean[0]


def two_clips(tmp_path, quiet_second=False):
    root = tmp_path / "sortie"
    (root / "12").mkdir(parents=True)
    make_video(root / "12" / "C0001.MP4")
    make_video(root / "12" / "C0002.MP4", volume=0.25 if quiet_second else 1.0)
    write_progress(root, {**rec(root, "C0001.MP4", "12", 3.0, 6.0), **rec(root, "C0002.MP4", "12", 3.0, 6.0)})
    return [root / "12" / "C0001.MP4", root / "12" / "C0002.MP4"]


# ── Pas d'accroc, son continu ────────────────────────────────────────────────
@pytest.mark.parametrize("mode,step", [("rapide", 0.02), ("compact", 0.0333)])
def test_frames_are_perfectly_regular_and_sound_matches(tmp_path, no_yolo, mode, step):
    out = tmp_path / "film.mp4"
    ok, _ = run_montage(two_clips(tmp_path), out, mode=mode)
    assert ok
    assert frame_steps(out) == {step}                       # aucune image tenue plus longtemps
    v, a = stream_duration(out, "v:0"), stream_duration(out, "a:0")
    assert abs(v - a) <= 0.03 and 14.9 <= v <= 15.1
    assert me.decodes_cleanly(out)


def test_fast_mode_copied_frames_have_no_duplicates(tmp_path, no_yolo):
    out = tmp_path / "film.mp4"
    clips = two_clips(tmp_path)
    assert run_montage(clips, out, mode="rapide")[0]
    md5 = subprocess.run([FFMPEG, "-v", "error", "-i", str(out), "-map", "0:v:0", "-f", "framemd5", "-"],
                         capture_output=True, text=True).stdout
    frames = [line.split(",")[-1] for line in md5.splitlines() if line and not line.startswith("#")]
    assert len(frames) == 750                               # 8 s + 7 s a 50 i/s, rien de trop
    assert all(a != b for a, b in zip(frames, frames[1:]))  # mire animee : jamais deux images identiques


# ── Son : volume egalise, fondus ─────────────────────────────────────────────
def test_gain_is_capped():
    assert me.clip_gain(-30.0) == 14.0 and me.clip_gain(-60.0) == me.MAX_BOOST_DB and me.clip_gain(-6.0) == -10.0
    assert me.clip_gain(None) == 0.0                         # silence ou son illisible : rien


@pytest.mark.parametrize("mode", ["rapide", "compact"])
def test_volume_is_normalized(tmp_path, no_yolo, mode):
    clips = two_clips(tmp_path, quiet_second=True)          # 2e clip 12 dB plus bas (sous le plafond)
    out = tmp_path / "film.mp4"
    assert run_montage(clips, out, mode=mode)[0]
    assert -18.5 <= loudness(out) <= -13.5                  # cible -16 LUFS
    quiet_src = loudness(clips[1]) - loudness(clips[0])
    quiet_out = loudness(out, 9.5, 4) - loudness(out, 2, 4)
    assert quiet_src < -10 and abs(quiet_out) <= 1.0        # memes volumes apres egalisation


@pytest.mark.parametrize("mode", ["rapide", "compact"])
def test_fades_everywhere(tmp_path, no_yolo, mode):
    out = tmp_path / "film.mp4"
    assert run_montage(two_clips(tmp_path), out, mode=mode)[0]
    d = me.probe(out)["duration"]
    mid = luma(out, 5.0, tmp_path)                          # mire en pleine lumiere
    assert mid > 60
    assert luma(out, 0.0, tmp_path) < mid / 8               # ouverture depuis le noir
    assert luma(out, d - 0.04, tmp_path) < mid / 8          # fin vers le noir
    assert luma(out, 8.0 - 0.04, tmp_path) < mid / 4        # fondu au noir au raccord (sortie du clip 1)
    assert luma(out, 8.0 + 0.02, tmp_path) < mid / 4        # ... et entree du clip 2
    assert luma(out, 12.0, tmp_path) > mid * 0.8            # puis de nouveau en pleine lumiere


# ── Coupes : marges avant / apres, a la main ─────────────────────────────────
def test_separate_margins_before_and_after(tmp_path, no_yolo):
    out = tmp_path / "film.mp4"
    ok, _ = run_montage(two_clips(tmp_path), out, margin_before=0.5, margin_after=3.0)
    assert ok
    # clip 1 : carte 0 -> 3, puis jusqu'a 6 + 3 = 9 s ; clip 2 : 3 - 0,5 = 2,5 -> 9 s
    assert abs(me.probe(out)["duration"] - (9.0 + 6.5)) <= 0.05


@pytest.mark.parametrize("mode", ["rapide", "compact"])
def test_manual_cuts(tmp_path, no_yolo, mode):
    clips = two_clips(tmp_path)
    items = [{"path": str(clips[0]), "start": 1.0, "end": 7.5, "arrival": 3.0},
             {"path": str(clips[1]), "start": 4.0, "end": 5.2}]
    events, out = [], tmp_path / "film.mp4"
    assert me.build_auto_montage(items, {"rallye": "R"}, str(out), "apex.pt", on_event=events.append, mode=mode)
    assert abs(me.probe(out)["duration"] - (6.5 + 1.2)) <= 0.05
    assert any("coupe à la main" in e.get("message", "") for e in events)
    m = json.loads(next(me.MEASURES_DIR.glob("*.json")).read_text())
    assert m["parametres"]["coupes_main"] == 2 and m["parametres"]["fenetres_tri"] == 0


def test_manual_cut_is_kept_inside_the_video(tmp_path, no_yolo):
    assert me._manual_cut(1, {"start": -3, "end": 99, "arrival": 3}, 10.0, 7.0) == (0.0, 10.0, 3.0)
    assert me._manual_cut(2, {"start": 9.9, "end": 2}, 10.0, 7.0) == (9.5, 10.0, 0.0)
    assert me._manual_cut(1, {"start": 2, "end": 8}, 10.0, 7.0) == (2.0, 8.0, 2.0)   # arrivee inconnue : 1/3
    assert me._manual_cut(1, {"start": "x", "end": 8}, 10.0, 7.0) is None


def test_plan_windows_for_the_page(tmp_path, fake_yolo, video):
    root = sorted_folder(tmp_path, video, names=("C0001.MP4",))
    other = make_video(tmp_path / "VID.mp4", car=(4, 7))
    res = me.plan_windows([root / "12" / "C0001.MP4", other], "apex.pt", margin_before=1, margin_after=2,
                          intro_max=7)
    assert [r["how"] for r in res] == ["tri", "détecté"]
    assert (res[0]["start"], res[0]["end"], res[0]["arrival"]) == (0.0, 8.0, 3.0)          # 1er : carte
    assert abs(res[1]["start"] - 3.0) <= 0.1 and abs(res[1]["end"] - 9.0) <= 0.1           # 4 - 1 ; 7 + 2
    assert res[1]["duration"] == pytest.approx(10.0, abs=0.05)


def test_b_frames_fall_back_to_compact(tmp_path, no_yolo):
    root = tmp_path / "sortie"
    (root / "12").mkdir(parents=True)
    make_video(root / "12" / "C0001.MP4", bframes=True)
    write_progress(root, rec(root, "C0001.MP4", "12", 3.0, 6.0))
    out = tmp_path / "film.mp4"
    ok, events = run_montage([root / "12" / "C0001.MP4"], out, mode="rapide")
    assert ok and me.probe(out)["fps"] == "30/1"
    assert any("images B" in e.get("message", "") for e in events)


# ── Carte de presentation ────────────────────────────────────────────────────
META = {"rallye": "Rallye du Mont-Blanc", "date": "12 septembre 2026", "pilote": "Jean Dupont",
        "copilote": "Marie Martin", "monteur": "Maxime", "numero": "12"}


def test_card_layout(tmp_path):
    out = tmp_path / "carte.png"
    assert card.render(META, out, 1920, 1080)
    img = Image.open(out).convert("RGBA")
    assert img.size == (1920, 1080)
    assert img.getpixel((1910, 540))[3] < 30                       # droite : l'image reste visible
    assert img.getpixel((10, 540))[3] > 180                         # gauche : assombrie pour le texte
    badge = img.getpixel((1920 - 81 - 30, 81 + 40))                 # dans le badge du numero (couleur Lincea)
    assert badge[:3] == card.ACCENT and badge[3] == 255
    bar = img.getpixel((int(0.075 * 1080 - 0.022 * 1080 + 3), 800))   # filet a gauche du titre
    assert bar[:3] == card.ACCENT


def test_card_uses_the_interface_fonts():
    assert card.font("sans", 40, 700).getname()[0] == "Inter"
    assert card.font("mono", 40, 700).getname()[0] == "JetBrains Mono"


def test_card_without_number_or_with_missing_fonts(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_path, "UI_DIR", tmp_path / "absent")       # polices introuvables : repli
    out = tmp_path / "carte.png"
    assert card.render({"rallye": "R"}, out, 1280, 720)
    assert Image.open(out).convert("RGBA").getpixel((1280 - 55, 55))[3] == 0   # pas de badge


def test_card_appears_and_disappears_in_the_film(tmp_path, no_yolo):
    out = tmp_path / "film.mp4"
    assert me.build_auto_montage([{"path": str(two_clips(tmp_path)[0])}], META, str(out), "apex.pt", mode="compact")
    # badge du numero (haut droite) : absent au tout debut, present a 1,5 s, parti a l'arrivee (3 s)
    def badge_luma(t):
        img = tmp_path / "b.png"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(out), "-frames:v", "1",
                        "-vf", "crop=60:60:1920-140:80", str(img)], check=True)
        return ImageStat.Stat(Image.open(img).convert("L")).mean[0]
    assert badge_luma(0.05) < 20 and badge_luma(1.5) > 100 and badge_luma(3.2) < 20
