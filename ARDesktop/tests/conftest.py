"""Rend src/ importable depuis les tests (engine.py, rallye_common.py...
ne sont pas un package installe, juste des modules a plat dans src/)."""
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
