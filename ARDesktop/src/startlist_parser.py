#!/usr/bin/env python3
"""Parseur de liste des engagés (startlist) -> CSV.

Avale les formats croisés du rallye amateur :
  - PDF texte (rallyego, FFSA...)  -> pdfplumber (tables / mots positionnels)
  - PDF scanné                     -> OCR (PaddleOCR)
  - Photo / capture d'ecran (.jpg/.png) d'un post Facebook -> OCR (PaddleOCR)

Sortie : un CSV  numero,pilote,copilote,voiture  qui sert à la fois
  - au moteur (croisement startlist),
  - à la recherche par NOM sur la plateforme (table `entries`).

IMPORTANT : l'extraction n'est jamais parfaite (OCR, mises en page variables).
Le CSV produit est destiné à une RELECTURE HUMAINE (l'écran d'édition dans
l'app, ou simplement ouvrir le CSV) avant publication. Mieux vaut un import
imparfait corrigé en 2 min qu'un faux automatique.

Dépendances : pip install pdfplumber  (+ paddleocr déjà présent pour les images)

Exemples
--------
    python startlist_parser.py engages-montbr25.pdf -o startlist.csv
    python startlist_parser.py liste_facebook.jpg   -o startlist.csv
"""
import argparse
import csv
import re
import sys
from pathlib import Path
from typing import List, Dict, Optional

# Mots-clés d'en-tête pour repérer les colonnes (insensible casse/accents).
HEADER_KEYS = {
    "numero": ["n°", "no", "num", "n "],
    "pilote": ["pilote", "concurrent"],
    "copilote": ["copilote", "co-pilote", "co pilote", "navigateur"],
    "voiture": ["voiture", "auto", "vehicule", "véhicule", "modele", "modèle"],
}

# Un numéro de course plausible : 1-3 chiffres + éventuelle lettre.
NUM_RE = re.compile(r"^\s*(\d{1,3}[A-Za-z]?)\b")


def _norm(s: str) -> str:
    return (s or "").strip().lower()


def _match_header(cell: str) -> Optional[str]:
    c = _norm(cell)
    for field, keys in HEADER_KEYS.items():
        if any(k in c for k in keys):
            return field
    return None


# ── PDF : extraction par table (le plus fiable quand le PDF a des colonnes) ──
def _rows_from_pdf_tables(pdf) -> List[Dict]:
    rows: List[Dict] = []
    for page in pdf.pages:
        for table in page.extract_tables() or []:
            if not table or len(table) < 2:
                continue
            # Cherche la ligne d'en-tête (celle qui matche le plus de colonnes connues)
            header_idx, mapping = None, {}
            for i, r in enumerate(table[:5]):
                m = {}
                for j, cell in enumerate(r):
                    field = _match_header(cell or "")
                    if field and field not in m:
                        m[field] = j
                if "numero" in m and len(m) >= 2:
                    header_idx, mapping = i, m
                    break
            if header_idx is None:
                continue
            for r in table[header_idx + 1:]:
                def get(field):
                    j = mapping.get(field)
                    return (r[j].strip() if j is not None and j < len(r) and r[j] else "")
                numero = get("numero")
                mnum = NUM_RE.match(numero)
                if not mnum:
                    continue
                rows.append({
                    "numero": mnum.group(1).upper(),
                    "pilote": get("pilote"),
                    "copilote": get("copilote"),
                    "voiture": get("voiture"),
                })
    return rows


# ── PDF : repli sur les mots positionnels regroupés en lignes ────────────────
def _lines_from_pdf_words(pdf) -> List[str]:
    lines = []
    for page in pdf.pages:
        words = page.extract_words(use_text_flow=False) or []
        words.sort(key=lambda w: (round(w["top"] / 3), w["x0"]))
        cur_top, buf = None, []
        for w in words:
            t = round(w["top"] / 3)
            if cur_top is None or t == cur_top:
                buf.append(w["text"])
            else:
                lines.append(" ".join(buf))
                buf = [w["text"]]
            cur_top = t
        if buf:
            lines.append(" ".join(buf))
    return lines


def extract_pdf(path: Path) -> List[Dict]:
    import pdfplumber
    with pdfplumber.open(str(path)) as pdf:
        rows = _rows_from_pdf_tables(pdf)
        if rows:
            return rows
        # Pas de table détectée -> heuristique ligne par ligne
        lines = _lines_from_pdf_words(pdf)
    return parse_text_lines(lines)


# ── Image : OCR (réutilise PaddleOCR comme le moteur) ───────────────────────
def extract_image(path: Path) -> List[Dict]:
    try:
        from paddleocr import PaddleOCR
    except ImportError:
        sys.exit("paddleocr requis pour lire une image. (déjà installé pour le moteur)")
    import cv2
    ocr = PaddleOCR(use_angle_cls=False, lang="fr", show_log=False)
    img = cv2.imread(str(path))
    if img is None:
        sys.exit(f"Image illisible : {path}")
    result = ocr.ocr(img, cls=False)
    # Regroupe les boîtes OCR en lignes par position verticale.
    boxes = []
    for page in result or []:
        for box, (text, conf) in page or []:
            ys = [p[1] for p in box]
            xs = [p[0] for p in box]
            boxes.append((sum(ys) / 4, sum(xs) / 4, text))
    boxes.sort(key=lambda b: (round(b[0] / 12), b[1]))
    lines, cur, buf = [], None, []
    for y, _x, text in boxes:
        band = round(y / 12)
        if cur is None or band == cur:
            buf.append(text)
        else:
            lines.append(" ".join(buf))
            buf = [text]
        cur = band
    if buf:
        lines.append(" ".join(buf))
    return parse_text_lines(lines)


# ── Heuristique ligne -> {numero, pilote, copilote, voiture} ─────────────────
def parse_text_lines(lines: List[str]) -> List[Dict]:
    """Repli générique : une ligne = un numéro en tête + le reste en noms/voiture.

    On reste prudent : on extrait le numéro (fiable) et on met le reste brut
    dans 'pilote' pour que l'humain redécoupe à la relecture. Mieux vaut une
    donnée honnête à corriger qu'un faux découpage.
    """
    rows = []
    for line in lines:
        m = NUM_RE.match(line)
        if not m:
            continue
        numero = m.group(1).upper()
        reste = line[m.end():].strip(" .-\t")
        if not reste:
            continue
        rows.append({"numero": numero, "pilote": reste, "copilote": "", "voiture": ""})
    return rows


def parse(path: Path) -> List[Dict]:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return extract_pdf(path)
    if ext in {".jpg", ".jpeg", ".png", ".bmp", ".tiff", ".webp"}:
        return extract_image(path)
    sys.exit(f"Format non supporté : {ext} (attendu : .pdf, .jpg, .png)")


def write_csv(rows: List[Dict], out_path: Path) -> None:
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["numero", "pilote", "copilote", "voiture"])
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser(description="Liste des engagés -> CSV.")
    ap.add_argument("input", help="Fichier startlist (.pdf, .jpg, .png)")
    ap.add_argument("-o", "--out", default="startlist.csv", help="CSV de sortie")
    args = ap.parse_args()

    src = Path(args.input).expanduser()
    if not src.is_file():
        sys.exit(f"Fichier introuvable : {src}")

    rows = parse(src)
    if not rows:
        print("⚠️  Aucun engagé détecté. Vérifie le fichier (qualité image / PDF).")
    write_csv(rows, Path(args.out))
    print(f"✓ {len(rows)} engagés écrits dans {args.out}")
    print("  -> Ouvre le CSV et corrige les éventuelles erreurs avant publication.")
    for r in rows[:8]:
        print(f"    {r['numero']:>4}  {r['pilote'][:40]}  | {r['copilote'][:20]} | {r['voiture'][:20]}")


if __name__ == "__main__":
    main()
