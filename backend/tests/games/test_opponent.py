import random
import statistics

import chess

from app.games.opponent import (
    Candidate,
    choose,
    clamp_rating,
    max_loss,
    pick_reply,
    temperature,
)
from tests.games.fakes import FlatAnalyser

CANDIDATES = [
    Candidate(chess.Move.from_uci(u), pct, loss)
    for u, pct, loss in [
        ("e2e4", 55.0, 0.0),
        ("d2d4", 54.0, 1.0),
        ("g1f3", 50.0, 5.0),
        ("a2a3", 40.0, 15.0),
        ("f2f3", 20.0, 35.0),
    ]
]


def average_loss(rating: int, draws: int = 2000) -> float:
    rng = random.Random(7)
    return statistics.fmean(choose(CANDIDATES, rating, rng).loss for _ in range(draws))


def test_stronger_coaches_lose_less():
    losses = [average_loss(r) for r in (600, 1200, 1800, 2400)]
    assert losses == sorted(losses, reverse=True)
    assert losses[-1] < 1.0 < losses[0]


def test_never_plays_a_move_past_its_cap():
    rng = random.Random(1)
    for rating in (1400, 1800, 2400):
        cap = max_loss(rating)
        assert all(choose(CANDIDATES, rating, rng).loss <= cap for _ in range(500))


def test_strength_curves_and_clamping():
    ratings = range(600, 2401, 100)
    temps = [temperature(r) for r in ratings]
    caps = [max_loss(r) for r in ratings]
    assert temps == sorted(temps, reverse=True) and caps == sorted(caps, reverse=True)
    assert clamp_rating(100) == 600 and clamp_rating(3000) == 2400


async def test_pick_is_legal_and_repeatable_from_its_seed():
    board = chess.Board()
    analyser = FlatAnalyser()
    picks = {(await pick_reply(analyser, board, 800, "game:1")).move for _ in range(3)}
    assert len(picks) == 1 and picks.pop() in board.legal_moves
    assert analyser.calls[0]["multipv"] == 5


async def test_a_forced_move_needs_no_search():
    board = chess.Board("7k/8/8/8/8/8/6q1/7K w - - 0 1")  # Kxg2 is the only move
    analyser = FlatAnalyser()
    pick = await pick_reply(analyser, board, 1500, "s")
    assert pick.move in board.legal_moves and analyser.calls == []
