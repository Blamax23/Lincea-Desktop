"""Constantes et regles metier partagees entre plusieurs modules.

Ces bouts de code etaient recopies dans engine.py, review_ai.py et
build_yolo_dataset.py (chacun evite volontairement d'importer les autres
pour ne pas tirer YOLO/OCR/cv2 juste pour un regex) -> ils avaient
divergent une fois (review_ai.is_valid_number acceptait encore "17B" apres
qu'engine.is_valid_number ait ete corrige). Ce module est le SEUL endroit
qui definit la regle -> plus possible de diverger.

Stdlib UNIQUEMENT : reste safe a importer depuis n'importe quel module, y
compris ceux qui evitent les dependances lourdes.
"""
import re
from pathlib import Path
from typing import Optional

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


# Excel FR enregistre souvent un CSV en Windows-1252 ("ANSI") plutot qu'en
# UTF-8. latin-1 en dernier : il decode n'importe quel octet, donc ne leve jamais.
_STARTLIST_ENCODINGS = ("utf-8-sig", "cp1252", "latin-1")


def load_startlist(path: Optional[str]) -> Optional[set]:
    """Numeros engages lus dans un CSV/TXT (separateurs : espaces , ;), ou None
    si pas de fichier / aucun numero valide."""
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    raw = p.read_bytes()
    for encoding in _STARTLIST_ENCODINGS:
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    numbers = set()
    for token in re.split(r"[\s,;]+", text):
        norm = normalize_number(token)
        if norm and is_valid_number(norm):
            numbers.add(norm)
    return numbers or None


def dedupe_dest_path(dest: Path) -> Path:
    """Renvoie un chemin libre dans le dossier de `dest` : si le nom est pris,
    essaie `<nom>_2<ext>`, `_3`, etc.

    Deux cartes SD/GoPro qui redemarrent leur numerotation (GOPR0001.MP4)
    peuvent finir dans le meme dossier : sans ca, shutil.copy/move ecrase
    silencieusement le premier fichier (perte definitive en mode Deplacer)."""
    if not dest.exists():
        return dest
    stem, suffix, parent = dest.stem, dest.suffix, dest.parent
    n = 2
    while True:
        candidate = parent / f"{stem}_{n}{suffix}"
        if not candidate.exists():
            return candidate
        n += 1
