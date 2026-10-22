"""Particularites de Windows (lincea_desktop/winsupport.py) et leurs usages.
Tous ces tests passent partout ; sous Windows (CI de l'installateur), ils
verifient en plus le vrai comportement du systeme : fichier en cours de
lecture deplace, chemins accentues, consoles masquees."""
import http.client
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from lincea_desktop import media_server, winsupport
from lincea_desktop.media_server import MediaServer
from lincea_desktop.verify import Verifier, VerifyError
from test_montage_engine import make_video


# ── Noms reserves ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name,reserved", [
    ("CON", True), ("con", True), ("Aux", True), ("NUL.txt", True), ("COM1", True), ("lpt9", True),
    ("CON.", True), ("CONTROLE", False), ("COM10", False), ("12", False), ("09TRD", False), ("", False),
])
def test_reserved_names(name, reserved):
    assert winsupport.is_reserved_name(name) is reserved


def test_verifier_refuses_reserved_folder_names(tmp_path):
    (tmp_path / "12").mkdir()
    (tmp_path / "12" / "C0001.MP4").write_bytes(b"v")
    v = Verifier(tmp_path)
    for bad in ("CON", "aux", "NUL.x"):
        with pytest.raises(VerifyError, match="réservé par Windows"):
            v.move("12/C0001.MP4", bad)
    assert v.move("12/C0001.MP4", "CONTROLE")["folder"] == "CONTROLE"


# ── Fichiers momentanement verrouilles ───────────────────────────────────────
def locked_error():
    exc = PermissionError(13, "Le processus ne peut pas acceder au fichier")
    exc.winerror = 32
    return exc


def test_retry_on_lock_waits_for_the_file(monkeypatch):
    monkeypatch.setattr(winsupport.time, "sleep", lambda s: None)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise locked_error()
        return "ok"

    assert winsupport.retry_on_lock(flaky) == "ok" and len(calls) == 3


def test_retry_on_lock_gives_up_and_ignores_other_errors(monkeypatch):
    monkeypatch.setattr(winsupport.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        winsupport.retry_on_lock(lambda: (_ for _ in ()).throw(locked_error()), attempts=3)
    calls = []

    def missing():
        calls.append(1)
        raise FileNotFoundError("absent")

    with pytest.raises(FileNotFoundError):
        winsupport.retry_on_lock(missing)
    assert len(calls) == 1                      # pas un verrou : pas de nouvel essai


def test_verifier_move_survives_a_brief_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(winsupport.time, "sleep", lambda s: None)
    (tmp_path / "12").mkdir()
    (tmp_path / "12" / "C0001.MP4").write_bytes(b"v")
    real, seen = shutil.move, []

    def antivirus_then_ok(src, dst):
        seen.append(src)
        if len(seen) == 1:
            raise locked_error()
        return real(src, dst)

    import lincea_desktop.verify as verify
    monkeypatch.setattr(verify.shutil, "move", antivirus_then_ok)
    assert Verifier(tmp_path).move("12/C0001.MP4", "21")["rel"] == "21/C0001.MP4"
    assert (tmp_path / "21" / "C0001.MP4").is_file()


def test_video_being_streamed_can_be_moved(tmp_path):
    """Le lecteur charge la video (connexion ouverte) pendant qu'on la range :
    sous Windows, il faut l'ouverture partagee pour que ca passe."""
    (tmp_path / "12").mkdir()
    clip = tmp_path / "12" / "C0001.MP4"
    clip.write_bytes(b"x" * 3_000_000)
    server = MediaServer()
    try:
        server.roots["v"] = tmp_path
        url = server.url("12/C0001.MP4")
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        conn.request("GET", url.split(str(server.port), 1)[1])
        res = conn.getresponse()
        assert res.status == 200 and res.read(65536)          # lecture commencee, pas finie
        moved = Verifier(tmp_path).move("12/C0001.MP4", "21")
        assert moved["rel"] == "21/C0001.MP4" and not clip.exists()
        conn.close()
    finally:
        server.close()


def test_open_shared_reads(tmp_path):
    p = tmp_path / "f.bin"
    p.write_bytes(b"abc")
    with winsupport.open_shared(p) as f:
        assert f.read() == b"abc"


# ── Consoles masquees ────────────────────────────────────────────────────────
def test_console_windows_are_hidden_on_windows(monkeypatch):
    seen = []

    def fake_init(self, *args, **kwargs):
        seen.append(kwargs.get("creationflags"))

    monkeypatch.setattr(subprocess.Popen, "__init__", fake_init)
    monkeypatch.setattr(winsupport, "_patched", False)
    assert winsupport.hide_console_windows("darwin") is False
    assert winsupport.hide_console_windows("win32") is True
    subprocess.Popen.__new__(subprocess.Popen).__init__(["ffmpeg"])
    subprocess.Popen.__new__(subprocess.Popen).__init__(["x"], creationflags=0x200)
    assert seen == [winsupport.CREATE_NO_WINDOW, 0x200]       # un choix explicite est garde


@pytest.mark.skipif(sys.platform != "win32", reason="Windows seulement")
def test_real_subprocess_still_works_with_hidden_console(monkeypatch):
    monkeypatch.setattr(winsupport, "_patched", False)
    original = subprocess.Popen.__init__
    try:
        winsupport.hide_console_windows()
        out = subprocess.run([sys.executable, "-c", "print('ok')"], capture_output=True, text=True)
        assert out.stdout.strip() == "ok"
    finally:
        subprocess.Popen.__init__ = original


# ── Chemins accentues (vignettes sans OpenCV) ────────────────────────────────
def test_thumbnails_with_accented_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(media_server, "THUMB_DIR", tmp_path / "Rémi" / "vignettes")
    videos = tmp_path / "Vidéos d'été"
    videos.mkdir()
    clip = make_video(videos / "Épreuve spéciale.MP4", seconds=3, car=(1, 2))
    thumb = media_server.make_thumbnail(clip)
    assert thumb is not None and Path(thumb).parent.name == "vignettes"
    with Image.open(thumb) as img:
        assert max(img.size) == media_server.THUMB_SIZE and img.format == "JPEG"
    photo = videos / "Photo n°12.jpg"
    Image.new("RGB", (2000, 1500), "red").save(photo)
    with Image.open(media_server.make_thumbnail(photo)) as img:
        assert max(img.size) == media_server.THUMB_SIZE
