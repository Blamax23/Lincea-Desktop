"""Rend lincea_desktop et le moteur (classifier/src) importables depuis les tests."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lincea_desktop import engine_path  # noqa: E402

engine_path.setup()

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _reports_in_tmp(tmp_path, monkeypatch):
    """Aucun test n'ecrit de remontee dans le vrai ~/.rallye_classifier."""
    from lincea_desktop import reports
    monkeypatch.setattr(reports, "REPORTS_DIR", tmp_path / "rapports")
