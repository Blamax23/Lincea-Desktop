"""_dedupe_dest_path() (engine.py) : evite l'ecrasement silencieux quand deux
fichiers source (ex: deux cartes SD/GoPro qui redemarrent leur numerotation)
portent le meme nom et finissent dans le meme dossier de sortie.
"""
from pathlib import Path

from engine import _dedupe_dest_path


def test_returns_same_path_when_free(tmp_path):
    dest = tmp_path / "GOPR0001.MP4"
    assert _dedupe_dest_path(dest) == dest


def test_appends_2_when_taken(tmp_path):
    (tmp_path / "GOPR0001.MP4").write_bytes(b"")
    assert _dedupe_dest_path(tmp_path / "GOPR0001.MP4") == tmp_path / "GOPR0001_2.MP4"


def test_increments_past_existing_suffixes(tmp_path):
    (tmp_path / "GOPR0001.MP4").write_bytes(b"")
    (tmp_path / "GOPR0001_2.MP4").write_bytes(b"")
    (tmp_path / "GOPR0001_3.MP4").write_bytes(b"")
    assert _dedupe_dest_path(tmp_path / "GOPR0001.MP4") == tmp_path / "GOPR0001_4.MP4"


def test_preserves_extension_and_folder(tmp_path):
    sub = tmp_path / "17"
    sub.mkdir()
    (sub / "photo.jpg").write_bytes(b"")
    result = _dedupe_dest_path(sub / "photo.jpg")
    assert result == sub / "photo_2.jpg"
    assert result.parent == sub


def test_does_not_collide_with_unrelated_files(tmp_path):
    (tmp_path / "GOPR0001.MP4").write_bytes(b"")
    (tmp_path / "OTHER.MP4").write_bytes(b"")
    assert _dedupe_dest_path(tmp_path / "GOPR0001.MP4") == tmp_path / "GOPR0001_2.MP4"
