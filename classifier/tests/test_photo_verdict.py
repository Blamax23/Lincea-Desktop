"""_photo_verdict() (engine.py) : decision du mode Photos.

Regression du biais d'origine : une photo n'a qu'UNE image, donc le vote
multi-frames de la video (numero vu sur >= 2 frames) envoyait quasiment
tout dans _A_VERIFIER. Ici la fiabilite repose sur l'accord entre variantes
d'image, l'absence d'hesitation et la liste des engages.
"""
import numpy as np

from engine import _photo_verdict


def _box(reads, yolo_conf=0.9):
    """reads : {numero: (nb_variantes_d_accord, meilleure_confiance)}."""
    return {
        "candidate": {"yolo_conf": yolo_conf, "crop": np.zeros((4, 4, 3), np.uint8)},
        "reads": {n: {"variants": {f"v{i}" for i in range(k)}, "best": conf}
                  for n, (k, conf) in reads.items()},
    }


def _numbers(verdict):
    return [(e["number"], e["reliable"]) for e in verdict]


def test_variants_agreeing_make_a_single_photo_reliable():
    assert _numbers(_photo_verdict([_box({"12": (3, 0.82)})], None)) == [("12", True)]


def test_one_very_sharp_read_is_enough():
    assert _numbers(_photo_verdict([_box({"12": (1, 0.95)})], None)) == [("12", True)]


def test_one_weak_read_stays_doubtful():
    assert _numbers(_photo_verdict([_box({"12": (1, 0.60)})], None)) == [("12", False)]


def test_hesitation_between_two_numbers_stays_doubtful():
    verdict = _photo_verdict([_box({"13": (2, 0.93), "18": (2, 0.91)})], None)
    assert _numbers(verdict) == [("13", False)]


def test_minor_competing_read_does_not_block():
    verdict = _photo_verdict([_box({"13": (3, 0.88), "18": (1, 0.70)})], None)
    assert _numbers(verdict) == [("13", True)]


def test_invalid_noise_is_ignored_and_empty_means_illegible():
    assert _photo_verdict([_box({"CJU": (4, 0.99)})], None) == []
    assert _numbers(_photo_verdict([_box({"CJU": (4, 0.99), "7": (1, 0.92)})], None)) == [("7", True)]


def test_startlist_has_the_last_word():
    startlist = {"12", "47"}
    assert _numbers(_photo_verdict([_box({"12": (1, 0.55)})], startlist)) == [("12", True)]
    assert _numbers(_photo_verdict([_box({"99": (4, 0.99)})], startlist)) == [("99", False)]


def test_startlist_breaks_a_tie_on_the_same_box():
    verdict = _photo_verdict([_box({"13": (2, 0.90), "18": (2, 0.95)})], {"13"})
    assert verdict[0]["number"] == "13"


def test_same_number_on_two_boxes_is_reliable():
    verdict = _photo_verdict([_box({"12": (1, 0.60)}), _box({"12": (1, 0.65)})], None)
    assert _numbers(verdict) == [("12", True)]


def test_two_cars_both_reliable_are_both_kept():
    verdict = _photo_verdict([_box({"12": (3, 0.9)}), _box({"47": (3, 0.9)}, yolo_conf=0.6)], None)
    assert sorted(_numbers(verdict)) == [("12", True), ("47", True)]


def test_doubtful_second_number_is_dropped():
    verdict = _photo_verdict([_box({"12": (3, 0.9)}), _box({"47": (1, 0.5)})], None)
    assert _numbers(verdict) == [("12", True)]
