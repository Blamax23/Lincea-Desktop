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

# Numero de rallye : 1 a 999 sans zero devant (17, 444), ou voiture ouvreuse
# 0 / 00 suivie eventuellement d'une lettre (0, 00, 0A, 00B). Jamais de
# chiffre apres un zero de tete : 08, 072, 007 n'existent pas.
VALID_NUMBER_REGEX = re.compile(r"^(?:[1-9]\d{0,2}|00?[A-Z]?)$")

# Images produites PAR le moteur a cote d'un media (pas des medias eux-memes) :
#   <photo>_crop.jpg                    crop du numero d'une photo
#   <base>_pNN_00h00m05s.jpg            crop d'un passage video
#   <...>_full.jpg                      image entiere (review IA)
_SIDECAR_STEM_REGEX = re.compile(r"(_crop|_full|_p\d{2}_\d{2}h\d{2}m\d{2}s)$")


def is_sidecar_image(path: Path) -> bool:
    """Vrai si `path` est une image generee par le moteur (crop, frame
    complete) et non une photo/video de l'utilisateur."""
    return (path.suffix.lower() in PHOTO_EXTENSIONS
            and _SIDECAR_STEM_REGEX.search(path.stem) is not None)


def media_in(folder: Path) -> list:
    """Medias de l'utilisateur (videos ET photos) d'un dossier, sans les
    images generees par le moteur. Liste vide si le dossier est illisible."""
    try:
        return sorted(f for f in folder.iterdir()
                      if f.is_file() and not f.name.startswith(".")
                      and f.suffix.lower() in MEDIA_EXTENSIONS
                      and not is_sidecar_image(f))
    except OSError:
        return []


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
    # Apres un 0 de tete il ne peut y avoir qu'une lettre : un '8' final est
    # alors un 'B' mal lu (0B lu 08, 00B lu 008).
    if not suffix and re.fullmatch(r"00?8", mapped_body):
        return mapped_body[:-1] + "B"
    return mapped_body + suffix


def is_valid_number(text: str) -> bool:
    """Format valide (voir VALID_NUMBER_REGEX) : 1 a 999 sans zero devant, ou
    voiture ouvreuse 0 / 00 avec une lettre eventuelle (0A, 00B).
    Rejete, car ce sont presque toujours des erreurs de lecture OCR :
    un concurrent avec lettre ('17B'), un zero suivi de chiffres ('08', '072')."""
    return VALID_NUMBER_REGEX.fullmatch(text or "") is not None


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


# ── Fichiers d'un dossier trie (pages Verifier des deux interfaces) ──────────
def _sidecar_pattern(clip_stem: str):
    return re.compile(rf"(^|_){re.escape(clip_stem)}(?=_p\d{{2}}_|_full$|_crop$|$)")


def is_sidecar_of(jpg_stem: str, clip_stem: str) -> bool:
    """Vrai si l'image (crop ou frame complete) appartient au clip.

    Noms produits par le moteur : un clip multi-passages et son crop partagent
    le meme radical ; une video rangee entiere garde son nom d'origine et ses
    crops s'appellent <sous-dossiers_><nom>_pNN_<timecode> ; le crop d'une
    photo s'appelle <photo>_crop. Aucune hypothese sur la marque de camera
    (Sony C0001, GoPro GOPR0001, DJI, iPhone...)."""
    if jpg_stem in (clip_stem, f"{clip_stem}_full", f"{clip_stem}_crop"):
        return True
    return re.search(rf"(^|_){re.escape(clip_stem)}_p\d{{2}}_", jpg_stem) is not None


def rename_sidecar(jpg_stem: str, old_clip_stem: str, new_clip_stem: str) -> str:
    """Radical de l'image une fois son clip renomme (ex: C0001 -> C0001_2),
    pour qu'elle reste associee au bon clip."""
    return _sidecar_pattern(old_clip_stem).sub(
        lambda m: m.group(1) + new_clip_stem, jpg_stem, count=1)


def sidecars_of(clip: Path) -> list:
    """Images (.jpg) a deplacer/supprimer avec le clip : crops + frame complete.
    Une photo .jpg n'est jamais son propre crop."""
    return [f for f in clip.parent.iterdir()
            if f.is_file() and f != clip and f.suffix.lower() == ".jpg"
            and is_sidecar_of(f.stem, clip.stem)]


def natural_key(name: str):
    """Tri 'numero' croissant tolerant au texte : 0A < 00A < 1 < 2 < 10 < 10A.
    Les chiffres comptent par valeur (0 == 00), le texte vient apres, et la
    longueur departage les egalites (0A avant 00A)."""
    chunks = []
    for part in re.split(r"(\d+)", name):
        if part.isdigit():
            chunks.append((0, int(part)))   # nombre : trie par valeur
        elif part:
            chunks.append((1, part))        # texte : apres les nombres
    return (chunks, len(name), name)
