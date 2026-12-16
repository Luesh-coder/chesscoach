import pytest
from chess.engine import Cp, Mate, MateGiven

from app.tools.engine.winpct import (
    BLUNDER,
    INACCURACY,
    MISTAKE,
    classify,
    is_winning_mate,
    win_pct,
    win_pct_from_cp,
)


def test_level_position_is_fifty():
    assert win_pct_from_cp(0) == 50


def test_known_value():
    # 50 + 50 * (2 / (1 + exp(-0.368208)) - 1)
    assert win_pct_from_cp(100) == pytest.approx(59.10, abs=0.01)


@pytest.mark.parametrize("cp", [35, 150, 420, 999])
def test_symmetric(cp):
    assert win_pct_from_cp(cp) + win_pct_from_cp(-cp) == pytest.approx(100)


def test_monotonic():
    values = [win_pct_from_cp(cp) for cp in range(-1200, 1201, 50)]
    assert values == sorted(values)


def test_clamped_at_a_thousand_centipawns():
    assert win_pct_from_cp(1000) == pytest.approx(97.54, abs=0.01)
    assert win_pct_from_cp(5000) == win_pct_from_cp(1000)
    assert win_pct_from_cp(-5000) == win_pct_from_cp(-1000)


def test_centipawn_score():
    assert win_pct(Cp(100)) == win_pct_from_cp(100)


@pytest.mark.parametrize(
    ("score", "expected"),
    [(Mate(3), 100.0), (Mate(1), 100.0), (MateGiven, 100.0), (Mate(-3), 0.0), (Mate(0), 0.0)],
)
def test_mates_are_certain(score, expected):
    assert win_pct(score) == expected


def test_winning_mate():
    assert is_winning_mate(Mate(2))
    assert is_winning_mate(MateGiven)
    assert not is_winning_mate(Mate(-2))
    assert not is_winning_mate(Mate(0))
    assert not is_winning_mate(Cp(900))


@pytest.mark.parametrize(
    ("drop", "expected"),
    [
        (0.0, "good"),
        (INACCURACY - 0.1, "good"),
        (INACCURACY, "inaccuracy"),
        (MISTAKE - 0.1, "inaccuracy"),
        (MISTAKE, "mistake"),
        (BLUNDER - 0.1, "mistake"),
        (BLUNDER, "blunder"),
        (80.0, "blunder"),
    ],
)
def test_thresholds(drop, expected):
    assert classify(drop) == expected


def test_best_move_is_best_whatever_the_drop():
    assert classify(30.0, is_best=True) == "best"


def test_missed_mate_is_at_least_an_inaccuracy():
    assert classify(2.5, missed_mate=True) == "inaccuracy"
    assert classify(12.0, missed_mate=True) == "mistake"
