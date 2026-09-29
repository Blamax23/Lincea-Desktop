"""Normalisation et validite des numeros de rallye (rallye_common.py).

Ces regles sont la seule source de verite pour engine.py ET review_ai.py
(voir rallye_common.py) - un bug ici casse le tri ET la Review IA d'un
seul coup, d'ou l'importance de les figer.
"""
import pytest

from rallye_common import normalize_number, is_valid_number


# ── normalize_number ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("raw, expected", [
    ("17", "17"),
    ("444", "444"),
    ("4", "4"),
    ("0B", "0B"),        # la lettre suffixe NE doit PAS etre digit-mappee (B->8)
    ("0b", "0B"),        # insensible a la casse
    (" 17 ", "17"),      # espaces autour
    ("17-", "17"),       # ponctuation parasite retiree
    ("O7", "07"),        # 'O' en tete = confusion OCR chiffre '0' (rejete ensuite)
    ("08", "0B"),        # apres un 0 : lettre seulement -> '8' = 'B' mal lu
    ("008", "00B"),
    ("OB", "0B"),
    ("80", "80"),        # le 8 n'est remappe qu'apres un 0 de tete
    ("I7", "17"),        # 'I' -> '1'
    ("S7", "57"),        # 'S' -> '5' (uniquement si PAS en position suffixe)
    ("", ""),
    ("   ", ""),
    ("---", ""),
])
def test_normalize_number(raw, expected):
    assert normalize_number(raw) == expected


def test_normalize_number_preserves_trailing_letter_not_digit_mapped():
    """Regression du fix historique : '0B' ne doit PAS devenir '08' (B est
    dans digit_map pour le corps, mais pas quand il est en position suffixe)."""
    assert normalize_number("0B") == "0B"
    assert normalize_number("0B") != "08"


# ── is_valid_number ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("text, expected", [
    ("17", True),
    ("4", True),
    ("444", True),
    ("0", True),
    ("0A", True),     # voiture ouvreuse : lettre autorisee UNIQUEMENT sur 0
    ("0B", True),
    ("0C", True),
    ("17B", False),   # regression testee explicitement : numero de concurrent
    ("42A", False),   # normal + lettre -> n'existe pas dans la convention rallye
    ("00", True),     # voitures ouvreuses 00 / 00A
    ("00B", True),
    ("08", False),    # zero de tete suivi d'un chiffre : n'existe pas
    ("072", False),
    ("007", False),
    ("000", False),
    ("000A", False),
    ("100", True),
    ("905", True),
    ("1234", False),  # plus de 3 chiffres
    ("", False),
    ("B", False),     # pas de partie numerique
    ("17BB", False),  # deux lettres
    ("1B7", False),   # lettre pas en position finale
])
def test_is_valid_number(text, expected):
    assert is_valid_number(text) is expected


def test_is_valid_number_rejects_competitor_with_letter_suffix():
    """Le cas concret qui a motive ce fix : un numero de concurrent normal
    lu avec une lettre suffixe est presque toujours une erreur OCR, pas une
    vraie voiture ouvreuse (0X)."""
    for bogus in ("17B", "42A", "5C", "123X"):
        assert is_valid_number(bogus) is False


def test_is_valid_number_accepts_opener_cars():
    for opener in ("0A", "0B", "0C", "0Z", "00A", "00B"):
        assert is_valid_number(opener) is True


def test_is_valid_number_rejects_leading_zero_followed_by_digits():
    """Apres 0 ou 00, il ne peut y avoir que des lettres."""
    for bogus in ("01", "08", "09", "072", "007", "0012"):
        assert is_valid_number(bogus) is False
