"""Constantes et regles metier partagees entre plusieurs modules.

Ces bouts de code etaient recopies dans engine.py, review_ai.py et
build_yolo_dataset.py (chacun evite volontairement d'importer les autres
pour ne pas tirer YOLO/OCR/cv2 juste pour un regex) -> ils avaient
divergent une fois (review_ai.is_valid_number acceptait encore "17B" apres
qu'engine.is_valid_number ait ete corrige). Ce module est le SEUL endroit
qui definit la regle -> plus possible de diverger.

Stdlib UNIQUEMENT (re, rien d'autre) : reste safe a importer depuis
n'importe quel module, y compris ceux qui evitent les dependances lourdes.
"""
import re

VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".wmv", ".mpg", ".mpeg", ".mts", ".m2ts", ".ts"}
PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | PHOTO_EXTENSIONS

VALID_NUMBER_REGEX = re.compile(r"^\d{1,3}[A-Z]?$")


def normalize_number(text: str) -> str:
    """Normalise un texte OCR en numero de rallye (chiffres + eventuelle
    lettre suffixe). Preserve la lettre suffixe finale (ex: '0B' ne
    devient pas '08')."""
    cleaned = re.sub(r"[^A-Z0-9]", "", (text or "").upper().strip())
    if not cleaned:
        return ""

    suffix = ""
    body = cleaned
    last = cleaned[-1]
    if last.isalpha() and last != "O":
        suffix = last
        body = cleaned[:-1]

    digit_map = {"O": "0", "D": "0", "G": "0", "I": "1", "L": "1", "S": "5", "B": "8"}
    mapped_body = "".join(digit_map.get(c, c) for c in body)
    return mapped_body + suffix


def is_valid_number(text: str) -> bool:
    """Format valide : 1-3 chiffres, avec une lettre suffixe UNIQUEMENT si le
    numero est '0' (voitures ouvreuses : 0A, 0B, 0C...). Un numero de
    concurrent normal ('17B', '42A') n'existe pas dans la convention rallye
    et signale presque toujours une erreur de lecture OCR -> rejete."""
    if not VALID_NUMBER_REGEX.fullmatch(text):
        return False
    if text[-1].isalpha() and text[:-1] != "0":
        return False
    return True
