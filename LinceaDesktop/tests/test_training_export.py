"""TEMPORAIRE (a retirer avec lincea_desktop/training_export.py) : copie des
corrections faites dans Verifier pour re-entrainer le modele."""
import csv
import threading

import pytest

from lincea_desktop import training_export as te
from lincea_desktop.api import Api


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(te, "ROOT", tmp_path / "Lincea_corrections")
    monkeypatch.setattr(te, "ENABLED", True)
    return te.ROOT


@pytest.fixture
def sortie(tmp_path):
    """Sortie de tri : un 12 a verifier (video + crop + image complete), un 7
    sur, un fichier sans resultat, une photo a verifier."""
    out = tmp_path / "Tri ES1"
    d = out / "_A_VERIFIER" / "12"
    d.mkdir(parents=True)
    (d / "C0004.MP4").write_bytes(b"video")
    (d / "C0004_p01_00h00m01s.jpg").write_bytes(b"crop")
    (d / "C0004_p01_00h00m01s_full.jpg").write_bytes(b"full")
    (d / "IMG_1.JPG").write_bytes(b"photo")
    (d / "IMG_1_crop.jpg").write_bytes(b"pcrop")
    (out / "7").mkdir()
    (out / "7" / "C0009.MP4").write_bytes(b"v9")
    (out / "_SANS_RESULTAT").mkdir()
    (out / "_SANS_RESULTAT" / "C0010.MP4").write_bytes(b"v10")
    return out


@pytest.fixture
def api(monkeypatch, sortie):
    monkeypatch.setattr(Api, "_detect", lambda self: self._machine_ready.set())
    monkeypatch.setattr(Api, "_flush_loop", lambda self: None)
    a = Api()
    a.verify_open(str(sortie))
    return a


def wait_copies():
    for t in threading.enumerate():
        if t.name == "corrections":
            t.join(5)


def rows(root):
    with open(root / te.CSV_NAME, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f, delimiter=";"))


@pytest.mark.parametrize("rel,expected", [
    ("_A_VERIFIER/12/C0004.MP4", "12"), ("_A_VERIFIER/_ILLISIBLE/C0003/C0003.MP4", "illisible"),
    ("_SANS_RESULTAT/C0010.MP4", "aucune voiture"), ("7/C0009.MP4", "7"), ("C.MP4", ""),
])
def test_number_of(rel, expected):
    assert te.number_of(rel) == expected


def listing(root):
    return {sub: sorted(p.name for p in (root / sub).iterdir()) if (root / sub).is_dir() else []
            for sub in te.FOLDERS}


def test_reading_error_copies_crop_and_full_image_only(api, root, sortie):
    res = api.verify_move("_A_VERIFIER/12/C0004.MP4", "21", "lecture")
    assert res["folder"] == "21"
    wait_copies()
    names = listing(root)
    assert names["videos"] == []                                    # pas de video pour la lecture
    stem = names["crops"][0].rsplit(".", 1)[0]
    assert stem.startswith("C0004 - 12 vers 21 - lecture - ") and names["images_full"] == [f"{stem}.jpg"]
    (row,) = rows(root)
    assert (row["cause"], row["video"], row["crop"]) == ("lecture", "", f"{stem}.jpg")


def test_detection_error_copies_the_video_too(api, root, sortie):
    res = api.verify_move("_A_VERIFIER/12/C0004.MP4", "21", "detection")
    assert res["folder"] == "21"
    wait_copies()
    names = listing(root)
    assert len(names["videos"]) == len(names["crops"]) == len(names["images_full"]) == 1
    stem = names["videos"][0].rsplit(".", 1)[0]
    assert stem.startswith("C0004 - 12 vers 21 - detection - ")
    assert names["crops"] == [f"{stem}.jpg"] and names["images_full"] == [f"{stem}.jpg"]
    assert (root / "videos" / names["videos"][0]).read_bytes() == b"video"
    assert (root / "crops" / names["crops"][0]).read_bytes() == b"crop"
    assert (root / "images_full" / names["images_full"][0]).read_bytes() == b"full"
    (row,) = rows(root)
    assert (row["ancien"], row["nouveau"], row["cause"], row["dossier_trie"]) == ("12", "21", "detection", "Tri ES1")
    assert (sortie / "21" / "C0004.MP4").is_file()               # l'original reste range (copie)
    assert api.corrections_info()["count"] == 1


def test_a_confirmation_is_not_a_correction(api, root):
    api.verify_move("_A_VERIFIER/12/C0004.MP4", "12")              # « C'est bien le 12 »
    wait_copies()
    assert not root.exists() and api.corrections_info()["count"] == 0


def test_no_car_and_missed_car_are_always_detection_errors(api, root):
    api.verify_move("7/C0009.MP4", "_SANS_RESULTAT", "lecture")     # fausse detection (« lecture » ignore)
    api.verify_move("_SANS_RESULTAT/C0010.MP4", "33")               # voiture ratee
    wait_copies()
    got = sorted((r["ancien"], r["nouveau"], r["cause"]) for r in rows(root))
    assert got == [("7", "aucune voiture", "detection"), ("aucune voiture", "33", "detection")]
    assert sorted(p.read_bytes() for p in (root / "videos").iterdir()) == [b"v10", b"v9"]


@pytest.mark.parametrize("old,new,chosen,expected", [
    ("12", "21", "lecture", "lecture"), ("12", "21", "detection", "detection"), ("12", "21", "?", "lecture"),
    ("12", "aucune voiture", "lecture", "detection"), ("aucune voiture", "8", None, "detection"),
])
def test_cause_of(old, new, chosen, expected):
    assert te.cause_of(old, new, chosen) == expected


def test_photo_goes_to_full_images_with_its_crop(api, root):
    api.verify_move("_A_VERIFIER/12/IMG_1.JPG", "40")
    wait_copies()
    assert [p.read_bytes() for p in (root / "images_full").iterdir()] == [b"photo"]
    assert [p.read_bytes() for p in (root / "crops").iterdir()] == [b"pcrop"]
    assert not (root / "videos").exists() or not list((root / "videos").iterdir())


def test_undo_removes_the_copy(api, root):
    res = api.verify_move("_A_VERIFIER/12/C0004.MP4", "21", "detection")
    api.verify_move("7/C0009.MP4", "8")
    wait_copies()
    api.verify_restore(res["rel"], "_A_VERIFIER/12")               # « Annuler »
    assert [r["nouveau"] for r in rows(root)] == ["8"]
    assert all(not p.name.startswith("C0004") for sub in te.FOLDERS for p in (root / sub).glob("*"))


def test_disabled(api, root, monkeypatch):
    monkeypatch.setattr(te, "ENABLED", False)
    api.verify_move("_A_VERIFIER/12/C0004.MP4", "21")
    wait_copies()
    assert not root.exists() and api.corrections_info()["enabled"] is False
