"""Page Verifier : association clip <-> images, et deplacement sans ecrasement."""
import tkinter

import pytest

from pages.review import is_sidecar_of, rename_sidecar


@pytest.mark.parametrize("jpg_stem, clip_stem", [
    ("C0785_p01_00h00m03s", "C0785"),                    # Sony, video rangee entiere
    ("Carte1_C0785_p01_00h00m03s", "C0785"),             # video venant d'un sous-dossier
    ("GOPR0001_p02_00h01m10s", "GOPR0001"),              # GoPro
    ("IMG_4521_p01_00h00m00s", "IMG_4521"),              # iPhone
    ("C0785_p01_00h00m03s", "C0785_p01_00h00m03s"),      # clip multi-passages
    ("C0785_p01_00h00m03s_full", "C0785_p01_00h00m03s"),
    ("C0785_full", "C0785"),                             # frame _SANS_RESULTAT
])
def test_sidecar_matches(jpg_stem, clip_stem):
    assert is_sidecar_of(jpg_stem, clip_stem)


@pytest.mark.parametrize("jpg_stem, clip_stem", [
    ("C0786_p01_00h00m03s", "C0785"),
    ("GOPR00012_p01_00h00m03s", "GOPR0001"),
    ("XC0785_p01_00h00m03s", "C0785"),
    ("C0785_2_p01_00h00m03s", "C0785"),
])
def test_sidecar_rejects_other_clips(jpg_stem, clip_stem):
    assert not is_sidecar_of(jpg_stem, clip_stem)


@pytest.mark.parametrize("jpg_stem, expected", [
    ("CarteB_C0001_p01_00h00m05s", "CarteB_C0001_2_p01_00h00m05s"),
    ("CarteB_C0001_p01_00h00m05s_full", "CarteB_C0001_2_p01_00h00m05s_full"),
    ("C0001_full", "C0001_2_full"),
    ("C0001", "C0001_2"),
])
def test_rename_sidecar_follows_clip(jpg_stem, expected):
    assert rename_sidecar(jpg_stem, "C0001", "C0001_2") == expected


@pytest.fixture
def review_page(tmp_path):
    import customtkinter as ctk
    try:
        root = ctk.CTk()
    except tkinter.TclError as exc:
        pytest.skip(f"pas d'affichage disponible : {exc}")
    from pages.review import ReviewPage
    page = ReviewPage(root)
    page.output_dir = tmp_path
    yield page
    root.destroy()


def test_move_clip_never_overwrites_same_name(review_page, tmp_path):
    for folder in ("12", "47"):
        (tmp_path / folder).mkdir()
    (tmp_path / "12" / "C0001.MP4").write_bytes(b"carte A")
    (tmp_path / "12" / "CarteA_C0001_p01_00h00m02s.jpg").write_bytes(b"crop A")
    (tmp_path / "47" / "C0001.MP4").write_bytes(b"carte B")
    (tmp_path / "47" / "CarteB_C0001_p01_00h00m05s.jpg").write_bytes(b"crop B")
    (tmp_path / "47" / "CarteB_C0001_p01_00h00m05s_full.jpg").write_bytes(b"full B")

    review_page.current_clip = tmp_path / "47" / "C0001.MP4"
    review_page.move_combo.set("12")
    review_page._move_clip()

    dest = tmp_path / "12"
    assert (dest / "C0001.MP4").read_bytes() == b"carte A"
    assert (dest / "C0001_2.MP4").read_bytes() == b"carte B"
    assert (dest / "CarteB_C0001_2_p01_00h00m05s_full.jpg").read_bytes() == b"full B"
    assert not any((tmp_path / "47").iterdir())
    assert review_page._crop_for_clip(dest / "C0001.MP4").read_bytes() == b"crop A"
    assert review_page._crop_for_clip(dest / "C0001_2.MP4").read_bytes() == b"crop B"


def test_move_clip_to_its_own_folder_is_a_no_op(review_page, tmp_path):
    (tmp_path / "12").mkdir()
    clip = tmp_path / "12" / "C0001.MP4"
    clip.write_bytes(b"x")

    review_page.current_clip = clip
    review_page.move_combo.set("12")
    review_page._move_clip()

    assert [f.name for f in (tmp_path / "12").iterdir()] == ["C0001.MP4"]
