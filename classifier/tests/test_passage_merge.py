"""_merge_passages() et _merge_distant_same_number() (engine.py) : fusion des
passages adjacents dans le temps (une voiture peut etre scindee en plusieurs
morceaux par une breve perte de detection), sans jamais fusionner deux VRAIES
voitures distinctes.

Extraites de run_basic_pipeline() specifiquement pour etre testables ici -
voir commentaires dans engine.py.
"""

from engine import _merge_passages, _merge_distant_same_number


def _p(start, end, number=None, distinct=0, reliable=False, illegible=False):
    """Petit passage synthetique (memes champs que le pipeline reel)."""
    d = {"start_sec": start, "end_sec": end, "distinct_frames": distinct,
         "reliable": reliable, "illegible": illegible}
    if number is not None:
        d["detected_number"] = number
    return d


# ── Cas de base ──────────────────────────────────────────────────────────────
def test_single_passage_untouched():
    passages = [_p(10.0, 15.0, "17", distinct=5, reliable=True)]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert len(fused) == 1
    assert fused[0]["detected_number"] == "17"


def test_far_apart_passages_stay_separate():
    """Deux passages tres eloignes dans le temps = deux voitures differentes,
    ne doivent jamais fusionner meme si aucun des deux n'est fiable."""
    passages = [_p(0.0, 5.0, "17", distinct=1), _p(100.0, 105.0, "42", distinct=1)]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert len(fused) == 2


def test_two_reliable_passages_never_merge_even_if_close():
    """Regle centrale : deux passages FIABLES proches avec des numeros
    DIFFERENTS restent deux voitures distinctes (ex: deux voitures qui se
    suivent de pres) - ne JAMAIS fusionner."""
    passages = [
        _p(10.0, 15.0, "17", distinct=6, reliable=True),
        _p(15.5, 20.0, "42", distinct=6, reliable=True),  # gap = 0.5s, tres proche
    ]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert len(fused) == 2
    numbers = {p["detected_number"] for p in fused}
    assert numbers == {"17", "42"}


def test_two_reliable_passages_same_number_do_merge():
    """Regression : une meme voiture coupee en deux par une breve occlusion
    peut etre lue comme FIABLE des deux cotes (chacun a assez de frames
    distinctes). Si le numero relu est identique, c'est tres probablement la
    MEME voiture - contrairement au cas ci-dessus (numeros differents), ici on
    DOIT fusionner (sinon : un seul passage se retrouve decoupe en 2 clips)."""
    passages = [
        _p(10.0, 15.0, "17", distinct=6, reliable=True),
        _p(15.5, 20.0, "17", distinct=6, reliable=True),  # meme numero, gap = 0.5s
    ]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert len(fused) == 1
    assert fused[0]["detected_number"] == "17"
    assert fused[0]["distinct_frames"] == 12
    assert fused[0]["start_sec"] == 10.0
    assert fused[0]["end_sec"] == 20.0


# ── Fusion lisible / illisible ───────────────────────────────────────────────
def test_readable_then_illegible_close_merges_keeps_readable():
    """'50' lu proprement, puis un fragment illisible juste apres (meme
    voiture qui ressort du cadre un instant) -> fusion, on garde le numero lu."""
    passages = [
        _p(10.0, 12.0, "50", distinct=3, reliable=True),
        _p(12.5, 13.0, illegible=True),  # gap = 0.5s < merge_window
    ]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert len(fused) == 1
    assert fused[0]["detected_number"] == "50"
    assert fused[0]["end_sec"] == 13.0  # la fenetre temporelle s'etend


def test_illegible_then_readable_close_merges_keeps_readable():
    """Meme chose dans l'autre sens (illisible D'ABORD, puis lu) - le
    classement par _keyrank doit garder le fragment avec un numero."""
    passages = [
        _p(10.0, 10.5, illegible=True),
        _p(11.0, 13.0, "103", distinct=4, reliable=True),
    ]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert len(fused) == 1
    assert fused[0]["detected_number"] == "103"
    assert fused[0]["start_sec"] == 10.0  # la fenetre temporelle s'etend vers l'avant


def test_two_illegible_fragments_merge_into_one_illegible():
    passages = [_p(10.0, 10.5, illegible=True), _p(10.8, 11.2, illegible=True)]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert len(fused) == 1
    assert "detected_number" not in fused[0]
    assert fused[0]["illegible"] is True


# ── merge_window (derive de passage_gap_seconds) ─────────────────────────────
def test_gap_beyond_merge_window_does_not_merge():
    """merge_window = max(passage_gap_seconds * 3, 4.0). Avec gap_seconds=2.0
    -> fenetre de 6s. Un ecart de 7s ne doit pas fusionner deux non-fiables."""
    passages = [_p(0.0, 5.0, distinct=1), _p(12.0, 15.0, distinct=1)]  # gap = 7s
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert len(fused) == 2


def test_gap_within_merge_window_merges_non_reliable():
    passages = [_p(0.0, 5.0, distinct=1), _p(9.0, 12.0, distinct=1)]  # gap = 4s < 6s
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert len(fused) == 1


def test_minimum_merge_window_is_four_seconds():
    """Meme avec un passage_gap_seconds tres petit, la fenetre minimale de
    fusion est 4.0s (max(gap*3, 4.0))."""
    passages = [_p(0.0, 1.0, distinct=1), _p(4.5, 5.5, distinct=1)]  # gap = 3.5s
    fused = _merge_passages(passages, passage_gap_seconds=0.1)  # gap*3 = 0.3s < 4.0
    assert len(fused) == 1  # fusionne grace au plancher de 4.0s


# ── distinct_frames s'additionnent quand on fusionne un numero detecte ──────
def test_distinct_frames_accumulate_on_merge():
    passages = [
        _p(0.0, 3.0, "17", distinct=3, reliable=False),
        _p(3.5, 6.0, "17", distinct=2, reliable=False),
    ]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert len(fused) == 1
    assert fused[0]["distinct_frames"] == 5


# ── Ordre d'entree quelconque : le tri par start_sec doit s'appliquer ───────
def test_input_order_does_not_matter():
    passages = [
        _p(20.0, 25.0, "42", distinct=5, reliable=True),
        _p(0.0, 5.0, "17", distinct=5, reliable=True),
    ]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert [p["detected_number"] for p in fused] == ["17", "42"]


# ── _merge_distant_same_number : rattrapage borne des occlusions longues ────
def test_distant_same_number_merges_within_max_gap():
    """Occlusion plus longue que la fenetre de _merge_passages (ex: voiture
    masquee par un batiment 20s) mais toujours sous le plafond -> fusion."""
    passages = [_p(0.0, 5.0, "17", distinct=3), _p(25.0, 30.0, "17", distinct=4)]  # gap = 20s
    merged = _merge_distant_same_number(passages)
    assert len(merged) == 1
    assert merged[0]["start_sec"] == 0.0
    assert merged[0]["end_sec"] == 30.0
    assert merged[0]["distinct_frames"] == 7


def test_distant_same_number_does_not_merge_beyond_max_gap():
    """Au-dela du plafond (30s par defaut) : on suppose un VRAI second passage
    du meme numero (boucle de stage, camera fixe revisitee) - pas de fusion,
    sinon un clip finirait par engloutir tout l'intervalle entre les deux."""
    passages = [_p(0.0, 5.0, "17", distinct=3), _p(200.0, 205.0, "17", distinct=4)]  # gap = 195s
    merged = _merge_distant_same_number(passages)
    assert len(merged) == 2


def test_distant_same_number_respects_custom_max_gap():
    passages = [_p(0.0, 5.0, "17", distinct=3), _p(15.0, 20.0, "17", distinct=4)]  # gap = 10s
    assert len(_merge_distant_same_number(passages, max_gap_seconds=5.0)) == 2
    assert len(_merge_distant_same_number(passages, max_gap_seconds=15.0)) == 1


def test_distant_same_number_different_numbers_untouched():
    passages = [_p(0.0, 5.0, "17", distinct=3), _p(10.0, 15.0, "42", distinct=4)]
    merged = _merge_distant_same_number(passages)
    assert len(merged) == 2
    assert {p["detected_number"] for p in merged} == {"17", "42"}


def test_distant_same_number_chains_successive_occlusions():
    """Trois fragments du meme numero, chacun a 20s du precedent (< plafond
    30s) : doivent tous se recoller en une seule entree (chainage)."""
    passages = [
        _p(0.0, 5.0, "17", distinct=2),
        _p(25.0, 30.0, "17", distinct=2),
        _p(50.0, 55.0, "17", distinct=2),
    ]
    merged = _merge_distant_same_number(passages)
    assert len(merged) == 1
    assert merged[0]["start_sec"] == 0.0
    assert merged[0]["end_sec"] == 55.0
    assert merged[0]["distinct_frames"] == 6


def test_distant_same_number_does_not_merge_unrelated_middle_car():
    """Le meme numero repasse apres un AUTRE numero entre les deux (pas de
    saut par-dessus) - chaque occurrence reste ancree a son fragment le plus
    proche dans le temps, comme prevu par la doc de la fonction."""
    passages = [
        _p(0.0, 5.0, "17", distinct=3),
        _p(10.0, 15.0, "42", distinct=3),
        _p(20.0, 25.0, "17", distinct=3),  # gap avec le "17" precedent = 15s < 30s
    ]
    merged = _merge_distant_same_number(passages)
    numbers = [p["detected_number"] for p in merged]
    assert numbers.count("42") == 1
    # Les deux "17" sont sous le plafond -> fusionnes en un seul.
    assert numbers.count("17") == 1
    assert len(merged) == 2


# ── Regles numeros differents (refonte multi-passages) ──────────────────────
def test_two_doubtful_different_numbers_stay_two_cars():
    """Avant : deux numeros differents proches fusionnaient des qu'un des deux
    n'etait pas fiable -> une voiture disparaissait."""
    passages = [_p(0.0, 3.0, "17", distinct=2), _p(5.0, 8.0, "42", distinct=2)]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert [p["detected_number"] for p in fused] == ["17", "42"]


def test_reliable_absorbs_single_frame_misread_and_keeps_its_number():
    passages = [_p(0.0, 5.0, "17", distinct=6, reliable=True), _p(6.0, 6.5, "11", distinct=1)]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert len(fused) == 1
    assert fused[0]["detected_number"] == "17"
    assert fused[0]["distinct_frames"] == 6
    assert fused[0]["end_sec"] == 6.5


def test_absorbed_fragment_never_makes_a_doubtful_number_reliable():
    """Avant : fusion d'un fiable '12' (3 frames) avec un douteux '47'
    (5 frames) -> on gardait '47' ET on le marquait fiable."""
    passages = [_p(0.0, 3.0, "12", distinct=3, reliable=True), _p(4.0, 6.0, "47", distinct=5)]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert [(p["detected_number"], p["reliable"]) for p in fused] == [("12", True), ("47", False)]


def test_illegible_absorbed_by_doubtful_keeps_it_doubtful():
    passages = [_p(0.0, 3.0, "12", distinct=1), _p(4.0, 5.0, illegible=True)]
    fused = _merge_passages(passages, passage_gap_seconds=2.0)
    assert len(fused) == 1
    assert (fused[0]["detected_number"], fused[0]["reliable"]) == ("12", False)
