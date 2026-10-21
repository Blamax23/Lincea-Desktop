"""Rend lincea_desktop et le moteur (classifier/src) importables depuis les tests."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lincea_desktop import engine_path  # noqa: E402

engine_path.setup()
