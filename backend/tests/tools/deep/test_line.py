"""Building and checking the line, against a scripted engine."""

import asyncio

import chess
import pytest
from chess.engine import Cp

from app.tools.deep import line as line_module
from app.tools.deep.line import LimitedAnalyser, build_line, search
from app.tools.engine.judge import judge_move
from tests.tools.deep.scripted import (
    KBGVT,
    KBGVT_LINE,
    ScriptedAnalyser,
    positions,
    script_line,
    ucis,
)


async def analyse(script, *, sans=KBGVT_LINE):
    """Judge the first move, search the position after it, and build the line."""
    analyser = ScriptedAnalyser(script)
    board = chess.Board(KBGVT)
    judgement = await judge_move(analyser, board, board.parse_san(sans[0]))
    first = await search(analyser, judgement.after, multipv=3)
    analyser.calls.clear()
    line = await build_line(analyser, judgement, first)
    return line, analyser


async def test_continuous_line_stops_two_plies_after_the_payoff():
    line, analyser = await analyse(script_line(KBGVT, KBGVT_LINE, 300))

    # The payoff is Nxb6 (ply 5), winning the queen back; two more plies are kept.
    assert [p.board.san(p.move) for p in line.plies] == KBGVT_LINE[:7]
    assert (line.spliced, line.extended, line.truncated) == (0, 0, False)
    # Every position after ply 1 is searched once: multipv 2 when White (the mover) is to move.
    searched = {c["fen"]: c["multipv"] for c in analyser.calls}
    boards = positions(KBGVT, KBGVT_LINE[:7])
    assert searched == {b.fen(): 2 if b.turn == chess.WHITE else 1 for b in boards[2:]}
    assert all(p.is_best for p in line.plies)
    assert {p.mover_win_pct for p in line.plies[1:]} == {round(line.plies[1].mover_win_pct, 1)}


async def test_only_moves_are_marked_on_the_movers_plies():
    line, _ = await analyse(script_line(KBGVT, KBGVT_LINE, 300, alternative_cp=-500))
    assert [p.only_move for p in line.plies] == [True, None, True, None, True, None, True]
    nd5 = line.plies[2]
    assert nd5.alternative is not None
    assert nd5.alternative.mover_win_pct < nd5.best_win_pct - 10


async def test_a_move_that_loses_ground_is_replaced():
    script = script_line(KBGVT, KBGVT_LINE, 300)
    # The first search's line has Black play Kd6 at ply 4, which the position after it shows
    # losing far more than Ke6 would: the line is replaced from ply 4 with that position's own.
    after_first = positions(KBGVT, KBGVT_LINE[:1])[-1].fen()
    detour = ["Kxe7", "Nd5+", "Kd6"]
    script[after_first] = [(Cp(-300), ucis(after_first, detour))]
    after_kd6 = positions(KBGVT, KBGVT_LINE[:3] + ["Kd6"])[-1]
    script[after_kd6.fen()] = [
        (Cp(900), [after_kd6.parse_san("Nxb6").uci()]),
        (Cp(0), [next(iter(after_kd6.legal_moves)).uci()]),
    ]

    line, _ = await analyse(script)
    assert line.spliced == 1
    assert [p.board.san(p.move) for p in line.plies] == KBGVT_LINE[:7]


async def test_without_splices_left_the_line_is_cut_short(monkeypatch):
    monkeypatch.setattr(line_module, "MAX_SPLICES", 0)
    script = script_line(KBGVT, KBGVT_LINE, 300)
    after_first = positions(KBGVT, KBGVT_LINE[:1])[-1].fen()
    script[after_first] = [(Cp(-300), ucis(after_first, ["Kxe7", "Nd5+", "Kd6"]))]
    after_kd6 = positions(KBGVT, KBGVT_LINE[:3] + ["Kd6"])[-1]
    script[after_kd6.fen()] = [
        (Cp(900), [after_kd6.parse_san("Nxb6").uci()]),
        (Cp(0), [next(iter(after_kd6.legal_moves)).uci()]),
    ]

    line, _ = await analyse(script)
    assert line.truncated is True
    assert [p.board.san(p.move) for p in line.plies] == KBGVT_LINE[:3]


async def test_a_line_that_ends_before_its_payoff_is_extended():
    script = script_line(KBGVT, KBGVT_LINE, 300)
    after_first = positions(KBGVT, KBGVT_LINE[:1])[-1].fen()
    script[after_first] = [(Cp(-300), ucis(after_first, ["Kxe7", "Nd5+"]))]

    line, _ = await analyse(script)
    assert line.extended == 1
    assert [p.board.san(p.move) for p in line.plies] == KBGVT_LINE[:7]


async def test_material_and_win_for_the_mover_on_every_ply():
    line, _ = await analyse(script_line(KBGVT, KBGVT_LINE, 300))
    assert line.plies[0].mover_win_pct == line.plies[0].best_win_pct  # the best move
    assert line.plies[0].score_after is not None
    assert all(0 < p.mover_win_pct < 100 for p in line.plies)


async def test_searches_share_the_limit():
    analyser = ScriptedAnalyser(script_line(KBGVT, KBGVT_LINE, 300), delay=0.01)
    limited = LimitedAnalyser(analyser, asyncio.Semaphore(2))
    boards = [b for b in positions(KBGVT, KBGVT_LINE) if not b.is_game_over()]
    await asyncio.gather(*(search(limited, b) for b in boards))
    assert len(analyser.calls) == len(boards)
    assert analyser.max_in_flight == 2


async def test_the_search_limit_follows_the_runtime_setting():
    line_module.set_search_limit(1)
    try:
        analyser = ScriptedAnalyser(script_line(KBGVT, KBGVT_LINE, 300), delay=0.01)
        limited = line_module.limited(analyser)
        boards = [b for b in positions(KBGVT, KBGVT_LINE) if not b.is_game_over()][:4]
        await asyncio.gather(*(search(limited, b) for b in boards))
        assert analyser.max_in_flight == 1
    finally:
        line_module.set_search_limit(None)


@pytest.mark.parametrize("searches", [0, -3])
def test_the_search_limit_is_at_least_one(searches):
    line_module.set_search_limit(searches)
    try:
        assert line_module._limit_size == 1
    finally:
        line_module.set_search_limit(None)
