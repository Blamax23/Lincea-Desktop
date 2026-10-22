"""Particularites de Windows, regroupees ici.

- hide_console_windows() : une app sans console (PyInstaller --windowed) qui
  lance un programme en ligne de commande (ffmpeg, ffprobe...) fait clignoter
  une fenetre noire a chaque appel. Le moteur (classifier/src) n'y peut rien
  sans etre modifie : on pose CREATE_NO_WINDOW par defaut sur tous les
  subprocess du processus, une fois, au lancement.
- open_shared() : sous Windows, un fichier ouvert normalement ne peut etre ni
  deplace ni supprime (WinError 32). Le serveur media garde la video ouverte
  tant que le lecteur la charge : on l'ouvre en partage complet
  (FILE_SHARE_DELETE) pour que Verifier puisse la ranger pendant la lecture.
- retry_on_lock() : un fichier peut aussi etre tenu un instant par un autre
  programme (antivirus, apercu de l'Explorateur, OneDrive) : on reessaie.
- is_reserved_name() : CON, PRN, AUX, NUL, COM1-9, LPT1-9 sont interdits
  comme nom de dossier sous Windows (refuses partout, pour des sorties de tri
  portables d'un systeme a l'autre).
"""
import os
import re
import subprocess
import sys
import time

CREATE_NO_WINDOW = 0x08000000
_RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(\..*)?$", re.I)
_patched = False


def hide_console_windows(platform: str = sys.platform) -> bool:
    """Ajoute CREATE_NO_WINDOW a tout subprocess.Popen qui ne precise pas
    creationflags (sans effet sur les programmes a fenetre). Vrai si pose."""
    global _patched
    if platform != "win32" or _patched:
        return False
    original = subprocess.Popen.__init__

    def __init__(self, *args, **kwargs):
        if not kwargs.get("creationflags"):
            kwargs["creationflags"] = CREATE_NO_WINDOW
        original(self, *args, **kwargs)

    subprocess.Popen.__init__ = __init__
    _patched = True
    return True


def open_shared(path):
    """Ouvre `path` en lecture binaire sans empecher qu'on le deplace ou le
    supprime pendant la lecture (Windows) ; open() ordinaire ailleurs."""
    if sys.platform != "win32":
        return open(path, "rb")
    import ctypes
    import msvcrt
    from ctypes import wintypes

    GENERIC_READ = 0x80000000
    SHARE_ALL = 0x1 | 0x2 | 0x4            # FILE_SHARE_READ | WRITE | DELETE
    OPEN_EXISTING = 3
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    handle = kernel32.CreateFileW(str(path), GENERIC_READ, SHARE_ALL, None, OPEN_EXISTING, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    return os.fdopen(fd, "rb")


def _locked(exc: OSError) -> bool:
    # 32 : fichier utilise par un autre processus ; 33 : portion verrouillee ;
    # 5 : acces refuse (souvent transitoire : antivirus, indexation).
    return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32, 33)


def retry_on_lock(fn, *args, attempts: int = 12, delay: float = 0.25, **kwargs):
    """Appelle fn ; si le fichier est momentanement verrouille, reessaie
    (environ 3 s au total) avant de laisser passer l'erreur."""
    for i in range(attempts):
        try:
            return fn(*args, **kwargs)
        except OSError as exc:
            if not _locked(exc) or i == attempts - 1:
                raise
            time.sleep(delay)


def is_reserved_name(name: str) -> bool:
    return bool(_RESERVED.match((name or "").strip().rstrip(". ")))
