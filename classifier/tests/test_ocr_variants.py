"""Preparation des crops avant OCR (build_ocr_variants)."""
import numpy as np

import engine


def _black_square_width(crop):
    """Largeur relative (largeur/hauteur) d'un carre noir apres preparation."""
    gray = engine.build_ocr_variants(crop)[0][1]
    ys, xs = np.where(gray < 100)
    return (xs.max() - xs.min() + 1) / (ys.max() - ys.min() + 1)


def test_crops_are_stretched_horizontally_before_ocr():
    # Un 7 etroit est lu "1" par PP-OCR ; elargi de 1,6, il est lu "7".
    crop = np.full((60, 60, 3), 255, np.uint8)
    crop[20:40, 20:40] = 0
    assert abs(_black_square_width(crop) - 1.6) < 0.05


def test_degenerate_crops_are_still_rejected():
    assert engine.build_ocr_variants(np.zeros((40, 2, 3), np.uint8)) == []
    assert engine.build_ocr_variants(np.zeros((0, 0, 3), np.uint8)) == []
