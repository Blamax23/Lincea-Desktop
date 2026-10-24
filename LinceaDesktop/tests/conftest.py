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


@pytest.fixture(autouse=True)
def _corrections_in_tmp(tmp_path, monkeypatch):
    """TEMPORAIRE (training_export) : rien dans le vrai ~/Lincea_corrections."""
    from lincea_desktop import training_export
    monkeypatch.setattr(training_export, "ROOT", tmp_path / "Lincea_corrections")


@pytest.fixture(autouse=True)
def _no_discord(monkeypatch):
    """TEMPORAIRE (beta) : les tests visent le site, sauf test_discord.py."""
    from lincea_desktop import discord_sink
    monkeypatch.delenv("LINCEA_DISCORD_WEBHOOK", raising=False)
    monkeypatch.setattr(discord_sink, "_BUILT_IN", "")
