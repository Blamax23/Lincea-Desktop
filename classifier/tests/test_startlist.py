"""load_startlist() (rallye_common.py) : lecture de la liste des engages."""
from rallye_common import load_startlist


def test_reads_numbers_with_mixed_separators(tmp_path):
    p = tmp_path / "engages.csv"
    p.write_text("12;47\n103, 0B 7", encoding="utf-8")
    assert load_startlist(str(p)) == {"12", "47", "103", "0B", "7"}


def test_utf8_with_bom(tmp_path):
    p = tmp_path / "engages.csv"
    p.write_text("12;47", encoding="utf-8-sig")
    assert load_startlist(str(p)) == {"12", "47"}


def test_excel_ansi_export_with_accents(tmp_path):
    # Export Excel FR "CSV (separateur: point-virgule)" = Windows-1252, pas UTF-8.
    p = tmp_path / "engages.csv"
    p.write_bytes("N°;Pilote\n12;Hélène\n47;Loïc\n".encode("cp1252"))
    assert load_startlist(str(p)) == {"12", "47"}


def test_missing_or_empty_path_returns_none(tmp_path):
    assert load_startlist(None) is None
    assert load_startlist("") is None
    assert load_startlist(str(tmp_path / "absent.csv")) is None


def test_file_without_numbers_returns_none(tmp_path):
    p = tmp_path / "engages.csv"
    p.write_text("Pilote;Copilote\n", encoding="utf-8")
    assert load_startlist(str(p)) is None
