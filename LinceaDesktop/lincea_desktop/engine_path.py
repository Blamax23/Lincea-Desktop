"""Rend le moteur importable (engine.py, licensing.py, app_common.py...).

Le moteur n'est PAS recopie ici : il vit dans classifier/src et sert aux
deux interfaces (CustomTkinter actuelle et Lincea Desktop) le temps de la
migration. Une fois compile (PyInstaller), les modules du moteur sont
embarques a plat, a cote de ceux-ci : rien a ajouter au chemin.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT.parent / "classifier" / "src"
UI_DIR = ROOT / "ui"


def setup():
    if getattr(sys, "frozen", False):
        return
    if str(ENGINE_DIR) not in sys.path:
        sys.path.insert(0, str(ENGINE_DIR))
