"""Résolution de ffmpeg/ffprobe — privilégie un binaire EMBARQUÉ (pour livrer un
.exe autonome qui marche sans installation), avec repli sur le PATH système.

Pour livrer un .exe autonome :
  - place ffmpeg(.exe) [et ffprobe(.exe)] dans  classifier/src/bin/
  - le build PyInstaller les embarque, et ce module les retrouve à l'exécution.
Sinon, le ffmpeg du PATH est utilisé (utile en dev / sur Mac avec `brew install ffmpeg`).
"""
import os
import sys
import shutil
from pathlib import Path

_EXT = ".exe" if sys.platform.startswith("win") else ""


def _base_dir() -> Path:
    # Dans un .exe PyInstaller, les ressources sont dans _MEIPASS.
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def _resolve(name: str) -> str:
    exe = name + _EXT
    base = _base_dir()
    # 1) binaire embarqué (bin/ à côté du code ou dans le bundle)
    for cand in (base / "bin" / exe, base / exe, base.parent / "bin" / exe):
        if cand.is_file():
            return str(cand)
    # 2) PATH système
    found = shutil.which(name)
    if found:
        return found
    # 3) dernier recours : le nom brut (échouera proprement si absent)
    return name


FFMPEG = _resolve("ffmpeg")
FFPROBE = _resolve("ffprobe")


def ffmpeg_available() -> bool:
    return os.path.isfile(FFMPEG) or shutil.which("ffmpeg") is not None
