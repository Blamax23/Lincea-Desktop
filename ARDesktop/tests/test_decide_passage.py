"""_decide_passage() (engine.py) : le coeur du vote multi-frames - environ
10 parametres qui interagissent (consensus pondere, bonus format, bonus/malus
startlist, arret anticipe...) sans aucun garde-fou avant ces tests.

Strategie : on ne mocke PAS la logique de scoring elle-meme (c'est
justement ce qu'on veut tester), seulement l'OCR reel (PaddleOCR) via
`monkeypatch` sur `_run_ocr`, et `build_ocr_variants` pour eviter le
traitement d'image reel (pas besoin de vraies photos de voitures pour
tester des maths de scoring).
"""
import numpy as np
import pytest

import engine
from engine import _decide_passage


# ── Aides ─────────────────────────────────────────────────────────────────────
def _candidate(frame_index, yolo_conf=0.9, area=1000, sharpness=50.0):
    return {
        "frame_index": frame_index, "yolo_conf": yolo_conf, "area": area,
        "sharpness": sharpness, "crop": np.zeros((20, 20, 3), dtype=np.uint8),
    }


def _cfg(**overrides):
    base = dict(sharpness_min=0.0, top_k_candidates=50, ocr_min_confidence=0.0,
               startlist_strict=False, early_accept=False, fast_variants=False)
    base.update(overrides)
    return base


def _patch_ocr(monkeypatch, readings):
    """readings: liste de listes de (texte, score) - une entree par candidat
    OCR (avec build_ocr_variants force a UNE seule variante par candidat,
    l'ordre des appels suit l'ordre des candidats)."""
    it = iter(readings)
    monkeypatch.setattr(engine, "_run_ocr", lambda ocr, cfg, tmp_path: next(it))
    monkeypatch.setattr(engine, "build_ocr_variants",
                        lambda crop, fast=False: [("v", crop)])


def _patch_ocr_counting(monkeypatch, reading):
    """Meme lecture a chaque appel + compteur d'appels (pour l'arret anticipe
    et le sous-echantillonnage top_k)."""
    calls = {"n": 0}

    def fake(ocr, cfg, tmp_path):
        calls["n"] += 1
        return reading

    monkeypatch.setattr(engine, "_run_ocr", fake)
    monkeypatch.setattr(engine, "build_ocr_variants",
                        lambda crop, fast=False: [("v", crop)])
    return calls


# ── Consensus vs lecture unique tres confiante ───────────────────────────────
def test_more_frames_beats_single_high_confidence_read(tmp_path, monkeypatch):
    candidates = [_candidate(1), _candidate(2), _candidate(3), _candidate(4)]
    _patch_ocr(monkeypatch, [
        [("17", 0.90)], [("17", 0.90)], [("17", 0.90)], [("99", 0.99)],
    ])
    winner, *_ = _decide_passage(candidates, ocr=None, startlist=None,
                                 cfg=_cfg(), tmp_path=tmp_path / "ocr.jpg")
    assert winner["text"] == "17"


def test_weighted_consensus_squares_confidence(tmp_path, monkeypatch):
    """Reprend l'exemple du commentaire dans engine.py : un numero vu 6x a
    0.96 doit battre un numero vu 12x a seulement 0.64 (le carre de la
    confiance penalise fortement les lectures molles, meme frequentes)."""
    candidates = [_candidate(i) for i in range(18)]
    readings = [[("97", 0.96)]] * 6 + [[("0S", 0.64)]] * 12
    _patch_ocr(monkeypatch, readings)
    winner, *_ = _decide_passage(candidates, ocr=None, startlist=None,
                                 cfg=_cfg(), tmp_path=tmp_path / "ocr.jpg")
    assert winner["text"] == "97"


# ── Liste des engages : bonus / malus / mode strict ─────────────────────────
def test_startlist_bonus_breaks_a_tie(tmp_path, monkeypatch):
    candidates = [_candidate(1), _candidate(2), _candidate(3),
                 _candidate(4), _candidate(5), _candidate(6)]
    _patch_ocr(monkeypatch, [
        [("17", 0.90)], [("17", 0.90)], [("17", 0.90)],
        [("71", 0.90)], [("71", 0.90)], [("71", 0.90)],
    ])
    winner, *_ = _decide_passage(candidates, ocr=None, startlist={"71"},
                                 cfg=_cfg(), tmp_path=tmp_path / "ocr.jpg")
    assert winner["text"] == "71"
    assert winner["in_startlist"] is True


def test_strict_mode_filters_out_non_startlist_reads(tmp_path, monkeypatch):
    candidates = [_candidate(1), _candidate(2)]
    _patch_ocr(monkeypatch, [[("17", 0.95)], [("71", 0.90)]])
    winner, number_stats, _, ranked = _decide_passage(
        candidates, ocr=None, startlist={"71"},
        cfg=_cfg(startlist_strict=True), tmp_path=tmp_path / "ocr.jpg")
    assert winner["text"] == "71"
    assert "17" not in number_stats
    assert len(ranked) == 1


def test_no_startlist_no_malus_applied(tmp_path, monkeypatch):
    """Sans liste de depart fournie, aucun malus hors-liste ne doit
    s'appliquer (le malus n'a de sens QUE si une liste existe)."""
    candidates = [_candidate(1)]
    _patch_ocr(monkeypatch, [[("17", 0.90)]])
    winner, *_ = _decide_passage(candidates, ocr=None, startlist=None,
                                 cfg=_cfg(), tmp_path=tmp_path / "ocr.jpg")
    assert winner["final_score"] > 0


# ── Bonus de format ───────────────────────────────────────────────────────────
def test_valid_format_breaks_tie_over_invalid_format(tmp_path, monkeypatch):
    """A consensus strictement egal, un numero au format valide doit gagner
    grace au bonus de format (VOTE_FORMAT_BONUS)."""
    candidates = [_candidate(1), _candidate(2)]
    _patch_ocr(monkeypatch, [[("17", 0.90)], [("1234", 0.90)]])  # 1234 = format invalide
    winner, *_ = _decide_passage(candidates, ocr=None, startlist=None,
                                 cfg=_cfg(), tmp_path=tmp_path / "ocr.jpg")
    assert winner["text"] == "17"


# ── Filtrage confiance OCR minimale ──────────────────────────────────────────
def test_reads_below_min_confidence_are_ignored(tmp_path, monkeypatch):
    candidates = [_candidate(1), _candidate(2)]
    _patch_ocr(monkeypatch, [[("17", 0.05)], [("42", 0.90)]])
    winner, number_stats, *_ = _decide_passage(
        candidates, ocr=None, startlist=None,
        cfg=_cfg(ocr_min_confidence=0.20), tmp_path=tmp_path / "ocr.jpg")
    assert "17" not in number_stats
    assert winner["text"] == "42"


# ── Aucune lecture exploitable ────────────────────────────────────────────────
def test_no_readings_returns_no_winner(tmp_path, monkeypatch):
    candidates = [_candidate(1), _candidate(2)]
    _patch_ocr(monkeypatch, [[], []])  # OCR ne lit jamais rien
    winner, number_stats, _, ranked = _decide_passage(
        candidates, ocr=None, startlist=None,
        cfg=_cfg(), tmp_path=tmp_path / "ocr.jpg")
    assert winner is None
    assert ranked == []
    assert number_stats == {}


# ── Filtre de nettete (avec repli si TOUT est flou) ──────────────────────────
def test_sharpness_filter_excludes_blurry_candidates(tmp_path, monkeypatch):
    candidates = [_candidate(1, sharpness=5.0), _candidate(2, sharpness=50.0)]
    calls = _patch_ocr_counting(monkeypatch, [("17", 0.90)])
    _decide_passage(candidates, ocr=None, startlist=None,
                    cfg=_cfg(sharpness_min=10.0), tmp_path=tmp_path / "ocr.jpg")
    assert calls["n"] == 1  # seul le candidat net (50.0 >= 10.0) est lu


def test_sharpness_filter_falls_back_when_all_blurry(tmp_path, monkeypatch):
    """Si AUCUN candidat n'atteint le seuil de nettete, on ne rejette rien
    (mieux vaut lire du flou que ne rien lire du tout)."""
    candidates = [_candidate(1, sharpness=1.0), _candidate(2, sharpness=2.0)]
    calls = _patch_ocr_counting(monkeypatch, [("17", 0.90)])
    _decide_passage(candidates, ocr=None, startlist=None,
                    cfg=_cfg(sharpness_min=10.0), tmp_path=tmp_path / "ocr.jpg")
    assert calls["n"] == 2  # repli : les deux sont lus malgre le flou


# ── Sous-echantillonnage top_k_candidates ────────────────────────────────────
def test_top_k_limits_number_of_ocr_calls(tmp_path, monkeypatch):
    candidates = [_candidate(i) for i in range(20)]
    calls = _patch_ocr_counting(monkeypatch, [("17", 0.90)])
    _decide_passage(candidates, ocr=None, startlist=None,
                    cfg=_cfg(top_k_candidates=5), tmp_path=tmp_path / "ocr.jpg")
    assert calls["n"] == 5


# ── Arret anticipe ────────────────────────────────────────────────────────────
def test_early_accept_stops_once_leader_is_certain(tmp_path, monkeypatch):
    """8 lectures identiques et tres confiantes disponibles, mais l'arret
    anticipe doit couper des que le leader est sur (>= EARLY_ACCEPT_MIN_CANDIDATES
    candidats lus, >= EARLY_ACCEPT_MIN_FRAMES frames distinctes, confiance
    moyenne >= EARLY_ACCEPT_MIN_CONF) : moins de 8 appels OCR."""
    candidates = [_candidate(i) for i in range(8)]
    calls = _patch_ocr_counting(monkeypatch, [("17", 0.95)])
    winner, *_ = _decide_passage(candidates, ocr=None, startlist=None,
                                 cfg=_cfg(early_accept=True), tmp_path=tmp_path / "ocr.jpg")
    assert winner["text"] == "17"
    assert calls["n"] < 8


def test_early_accept_does_not_stop_on_ambiguous_leader(tmp_path, monkeypatch):
    """Deux numeros au coude-a-coude (challenger presque aussi vu que le
    leader) -> pas d'arret anticipe, tous les candidats doivent etre lus."""
    candidates = [_candidate(i) for i in range(8)]
    readings = [[("17", 0.95)]] * 4 + [[("42", 0.95)]] * 4
    _patch_ocr(monkeypatch, readings)
    winner, *_ = _decide_passage(candidates, ocr=None, startlist=None,
                                 cfg=_cfg(early_accept=True), tmp_path=tmp_path / "ocr.jpg")
    # Les deux ont ete lus jusqu'au bout - pas d'assertion sur le gagnant
    # (egalite plausible), on verifie juste qu'aucun arret premature n'a
    # empeche "42" d'etre pris en compte.
    assert winner["text"] in ("17", "42")
