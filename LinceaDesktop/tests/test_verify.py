"""Page Verifier, cote Python : lecture du dossier trie, corrections, et
serveur des medias (jeton, perimetre, requetes partielles)."""
import urllib.error
import urllib.request

import pytest

from lincea_desktop.media_server import MediaServer
from lincea_desktop.verify import DOUBT, NORES, Verifier, VerifyError


@pytest.fixture
def out(tmp_path):
    """Sortie de tri typique : un numero fiable, un douteux, un illisible."""
    root = tmp_path / "sortie"
    (root / "12").mkdir(parents=True)
    (root / "12" / "C0001.MP4").write_bytes(b"v1")
    (root / "12" / "C0001_p01_00h00m04s.jpg").write_bytes(b"crop")
    (root / "12" / "C0001_p01_00h00m04s_full.jpg").write_bytes(b"full")
    d = root / DOUBT / "71"
    d.mkdir(parents=True)
    (d / "C0002.MP4").write_bytes(b"v2")
    (d / "C0002_p01_00h00m02s.jpg").write_bytes(b"crop2")
    i = root / DOUBT / "_ILLISIBLE" / "C0003"
    i.mkdir(parents=True)
    (i / "C0003.MP4").write_bytes(b"v3")
    (root / NORES).mkdir()
    (root / NORES / "C0004.MP4").write_bytes(b"v4")
    (root / "_DEBUG").mkdir()
    return root


def test_tree_counts_and_hides_technical_folders(out):
    t = Verifier(out).tree()
    assert t["todo"] == 2
    assert [n["name"] for n in t["numbers"]] == ["12"]
    assert [c["name"] for c in t["doubt"]["children"]] == ["71", "_ILLISIBLE"]
    assert t["nores"]["count"] == 1


def test_files_link_crop_full_and_timecode(out):
    (f,) = Verifier(out).files("12")
    assert f["crop"] == "12/C0001_p01_00h00m04s.jpg"
    assert f["full"] == "12/C0001_p01_00h00m04s_full.jpg"
    assert f["timecode"] == "00:00:04" and f["kind"] == "video"


def test_confirming_a_doubt_moves_images_and_prunes_empty_folder(out):
    v = Verifier(out)
    assert v.suggested_for_folder(f"{DOUBT}/71") == "71"
    assert v.suggested_for_folder(f"{DOUBT}/_ILLISIBLE/C0003") is None
    res = v.move(f"{DOUBT}/71/C0002.MP4", "71")
    assert res == {"rel": "71/C0002.MP4", "folder": "71"}
    assert (out / "71" / "C0002_p01_00h00m02s.jpg").exists()
    assert not (out / DOUBT / "71").exists()          # dossier douteux vide supprime
    assert v.tree()["todo"] == 1


def test_move_never_overwrites_and_renames_images(out):
    (out / DOUBT / "71" / "C0001.MP4").write_bytes(b"autre")
    (out / DOUBT / "71" / "C0001_p01_00h00m09s.jpg").write_bytes(b"c")
    res = Verifier(out).move(f"{DOUBT}/71/C0001.MP4", "12")
    assert res["rel"] == "12/C0001_2.MP4"
    assert (out / "12" / "C0001.MP4").read_bytes() == b"v1"
    assert (out / "12" / "C0001_2_p01_00h00m09s.jpg").exists()


def test_undo_restores_the_original_folder(out):
    v = Verifier(out)
    res = v.move(f"{DOUBT}/71/C0002.MP4", "45")
    v.restore(res["rel"], f"{DOUBT}/71")
    assert (out / DOUBT / "71" / "C0002.MP4").exists()
    assert (out / DOUBT / "71" / "C0002_p01_00h00m02s.jpg").exists()
    assert not (out / "45" / "C0002.MP4").exists()


@pytest.mark.parametrize("target", ["", "a/b", "..", "_PERSO", "x" * 41, "a:b"])
def test_unsafe_folder_names_are_refused(out, target):
    with pytest.raises(VerifyError):
        Verifier(out).move("12/C0001.MP4", target)


@pytest.mark.parametrize("typed, folder", [("09TRD", "09TRD"), ("Ouvreuse 1", "Ouvreuse 1"),
                                            ("0b", "0B"), ("08", "08")])
def test_any_folder_name_is_accepted(out, typed, folder):
    assert Verifier(out).move("12/C0001.MP4", typed)["folder"] == folder
    assert (out / folder / "C0001.MP4").exists()


def test_existing_folder_is_reused_whatever_the_case(out):
    (out / "Ouvreuse").mkdir()
    assert Verifier(out).move("12/C0001.MP4", "OUVREUSE")["folder"] == "Ouvreuse"


def test_no_car_and_delete(out):
    v = Verifier(out)
    v.move(f"{DOUBT}/_ILLISIBLE/C0003/C0003.MP4", NORES)
    assert (out / NORES / "C0003.MP4").exists()
    assert not (out / DOUBT / "_ILLISIBLE").exists()
    v.delete("12/C0001.MP4")
    assert list((out / "12").iterdir()) == []         # images supprimees avec la video
    assert (out / "12").exists()                       # un numero de la racine reste


def test_paths_outside_the_folder_are_refused(out):
    with pytest.raises(VerifyError):
        Verifier(out).delete("../../etc/passwd")


def test_create_and_delete_empty_folder(out):
    v = Verifier(out)
    assert v.create("0b") == "0B"
    with pytest.raises(VerifyError):
        v.create("0B")
    v.delete_folder("0B")
    with pytest.raises(VerifyError, match="Vide-le"):
        v.delete_folder("12")
    with pytest.raises(VerifyError):
        v.delete_folder(NORES)


def _get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, dict(r.headers), r.read()


def test_media_server_serves_ranges_inside_root_only(out):
    srv = MediaServer()
    try:
        srv.roots["v"] = out
        status, headers, body = _get(srv.url("12/C0001.MP4"))
        assert (status, body) == (200, b"v1") and headers["Content-Type"] == "video/mp4"
        status, headers, body = _get(srv.url("12/C0001_p01_00h00m04s_full.jpg"), {"Range": "bytes=1-2"})
        assert (status, body, headers["Content-Range"]) == (206, b"ul", "bytes 1-2/4")
        for bad in (srv.url("../sortie/12/C0001.MP4").replace("/f/", "/f/..%2F"),
                    srv.url("12/C0001.MP4").replace(srv.token, "mauvais-jeton"),
                    srv.url("12/absent.MP4")):
            with pytest.raises(urllib.error.HTTPError):
                _get(bad)
    finally:
        srv.close()
