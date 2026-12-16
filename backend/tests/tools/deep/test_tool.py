"""The deep_analysis tool and its story, against a scripted engine."""

import chess
import pytest
from chess.engine import Cp, Mate

import app.tools.deep.tool  # noqa: F401  (registers the tool)
from app.tools.context import TurnContext
from app.tools.deep.story import Payoff, find_payoff, material_track
from app.tools.engine.pool import set_engine_pool
from app.tools.registry import ToolRegistry, registry
from tests.tools.deep.scripted import (
    KBGVT,
    KBGVT_LINE,
    Z0QLM,
    ScriptedAnalyser,
    positions,
    script_line,
)


def moves(fen, sans):
    board = chess.Board(fen)
    out = []
    for san in sans:
        out.append(board.parse_san(san))
        board.push(out[-1])
    return chess.Board(fen), out


# Payoff


def test_payoff_is_where_the_material_comes_back():
    board, line = moves(KBGVT, KBGVT_LINE[:7])
    assert material_track(board, line) == [3, -6, -6, -6, 3, 3, 3]
    payoff = find_payoff(board, line)
    assert (payoff.ply, payoff.kind, payoff.material) == (5, "material_won", 3)


def test_payoff_waits_while_the_offered_piece_still_hangs():
    # Puzzle r5hpQ (CC0): Rxh2+ takes a pawn but leaves the rook en prise; Nxd2 cashes in.
    fen = "r3k2r/pp3p2/2qppbp1/2p1n3/2P1P1P1/3PBP2/PP1Q1NKP/R4R2 b kq - 1 18"
    board, line = moves(fen, ["Rxh2+", "Kg3", "Bh4+", "Kxh2", "Nxf3+", "Kh3", "Nxd2"])
    payoff = find_payoff(board, line)
    assert (payoff.ply, payoff.kind) == (7, "material_won")
    assert find_payoff(board, line[:3]) is None


def test_mate_is_a_payoff():
    board, line = moves(Z0QLM, ["Qxh7+", "Kxh7", "Rh3#"])
    payoff = find_payoff(board, line)
    assert (payoff.ply, payoff.kind, payoff.material) == (3, "mate", -8)


def test_a_pawn_back_is_no_payoff_but_the_mate_is():
    # Puzzle vPv46 (CC0), as the engine defends: Kxh7 takes a pawn instead of the bishop.
    fen = "r4r1k/ppp4P/5ppB/2b5/2P1p3/6QP/PqP1K3/R5R1 w - - 0 27"
    board, line = moves(fen, ["Bg7+", "Kxh7", "Qxg6+", "Kg8", "Bxf6#"])
    assert material_track(board, line)[:3] == [0, -1, 0]
    payoff = find_payoff(board, line)
    assert (payoff.ply, payoff.kind) == (5, "mate")


def test_a_mate_right_after_the_material_is_the_payoff():
    fen = "3qn1k1/ppp2ppp/8/8/8/8/PPP2PPP/3RR1K1 w - - 0 1"
    board, line = moves(fen, ["Rxd8", "a6", "Rdxe8#"])
    assert find_payoff(board, line) == Payoff(3, "mate", 12)
    board, line = moves(fen, ["Rxd8", "a6", "h3", "h6", "Rdxe8#"])
    assert find_payoff(board, line) == Payoff(1, "material_won", 9)  # the mate comes too late


def test_no_payoff_while_material_stays_down():
    board, line = moves(KBGVT, KBGVT_LINE[:4])
    assert find_payoff(board, line) is None


# The tool


@pytest.fixture
def reg():
    test_registry = ToolRegistry()
    test_registry.register(registry.get("deep_analysis"))
    return test_registry


@pytest.fixture
def engine():
    def install(script, fallback=False):
        analyser = ScriptedAnalyser(script, fallback=fallback)
        set_engine_pool(analyser)
        return analyser

    yield install
    set_engine_pool(None)


async def call(reg, fen, move):
    ctx = TurnContext.start(initial_fen=fen)
    return await reg.call("deep_analysis", {"fen": fen, "move": move}, ctx), ctx


async def test_brilliant_queen_sacrifice(reg, engine):
    engine(script_line(KBGVT, KBGVT_LINE, 300, alternative_cp=-200))
    result, ctx = await call(reg, KBGVT, "Qxe7+")
    assert result.ok, result.error
    out = result.output

    assert (out["move"], out["mover"]) == ("Qxe7+", "white")
    assert out["verdict"]["classification"] == "brilliant"
    assert out["verdict"]["only_move"] is True
    assert out["sacrifice"] == {"points": 6, "squares": ["e7"], "accepted": True}
    assert out["threat"] is None  # the move gives check
    assert [(d["move"], d["accepts"]) for d in out["defences"]] == [("Kxe7", True)]

    assert [p["move"] for p in out["line"]] == KBGVT_LINE[:7]
    assert [p["material"] for p in out["line"]] == [3, -6, -6, -6, 3, 3, 3]
    assert [p["by"] for p in out["line"]][:2] == ["white", "black"]
    assert "fork" in out["line"][2]["motifs"]  # Nd5+
    assert out["payoff"] == {"ply": 5, "kind": "material_won", "material": 3}
    assert out["ends_in"] is None

    conversion = out["conversion"]
    assert conversion["with_move"] == out["verdict"]["mover_win_pct_after"]
    assert conversion["without_move"] < conversion["with_move"]
    assert conversion["if_accepted"] is not None and conversion["if_declined"] is None
    assert (conversion["material_low"], conversion["material_end"]) == (-6, 3)

    kinds = [(m["ply"], m["kind"]) for m in out["key_moments"]]
    assert kinds[:3] == [(1, "sacrifice"), (1, "only_move"), (2, "defence")]
    assert (3, "motif") in kinds and (5, "payoff") in kinds
    assert kinds == sorted(kinds, key=lambda k: k[0])
    summaries = {m["kind"]: m["summary"] for m in out["key_moments"]}
    assert summaries["sacrifice"] == "Qxe7+ gives up the queen on e7 (6 points net)"
    assert summaries["payoff"] == "Nxb6 wins material: White is +3 compared with before Qxe7+"

    # Every position in the result is citable in this turn.
    assert out["position"]["pos"] == 1
    assert all(p["position"]["pos"] for p in out["line"])
    assert ctx.fen(out["line"][2]["position"]["pos"]) == positions(KBGVT, KBGVT_LINE[:2])[-1].fen()
    king = out["defender_king"]
    assert king["before"]["square"] == "e8" and king["after_reply"]["square"] == "e7"


async def test_a_quiet_move_gets_a_threat(reg, engine):
    board = chess.Board(KBGVT)
    quiet = board.parse_san("g3")
    after = board.copy()
    after.push(quiet)
    passed = after.copy(stack=False)
    passed.push(chess.Move.null())
    passed = chess.Board(passed.fen())  # White to move again
    engine(
        {
            KBGVT: [(Cp(250), [quiet.uci()]), (Cp(100), [board.parse_san("a3").uci()])],
            passed.fen(): [(Cp(900), [passed.parse_san("Qxe7+").uci()])],
        },
        fallback=True,
    )

    result, _ = await call(reg, KBGVT, "g3")
    assert result.ok, result.error
    out = result.output
    assert out["sacrifice"] is None
    assert out["threat"]["move"] == "Qxe7+"
    assert out["threat"]["mover_win_pct"] > out["verdict"]["mover_win_pct_after"]
    [threat] = [m for m in out["key_moments"] if m["kind"] == "threat"]
    assert threat["summary"].startswith("g3 threatens Qxe7+: if Black ignores it, White is at")


async def test_a_mating_move(reg, engine):
    board = chess.Board(Z0QLM)
    board.push_san("Qxh7+")
    board.push_san("Kxh7")
    fen = board.fen()
    mate = board.parse_san("Rh3#")
    quiet = next(m for m in board.legal_moves if m != mate)
    engine({fen: [(Mate(1), [mate.uci()]), (Cp(0), [quiet.uci()])]})

    result, _ = await call(reg, fen, "Rh3#")
    assert result.ok, result.error
    out = result.output
    assert out["defences"] == [] and out["threat"] is None
    assert [p["move"] for p in out["line"]] == ["Rh3#"]
    assert out["line"][0]["eval"] is None
    assert out["ends_in"] == "checkmate"
    assert out["payoff"] == {"ply": 1, "kind": "mate", "material": 0}
    assert any(
        m["kind"] == "payoff" and m["summary"] == "Rh3# is checkmate" for m in out["key_moments"]
    )


async def test_a_bad_move_is_refused(reg, engine):
    script = script_line(KBGVT, KBGVT_LINE, 300)
    board = chess.Board(KBGVT)
    blunder = board.parse_san("Qe4")
    script[KBGVT].append((Cp(-800), [blunder.uci()]))
    engine(script, fallback=True)
    result, _ = await call(reg, KBGVT, "Qe4")
    assert result.error.code == "not_a_good_move"
    assert result.error.details == {"classification": "blunder"}
    assert "evaluate_move" in result.error.message


async def test_illegal_and_finished(reg, engine):
    engine({})
    result, _ = await call(reg, KBGVT, "Qxe8")
    assert result.error.code == "illegal_move"
    over = "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3"
    result, _ = await call(reg, over, "e4")
    assert result.error.code == "game_over"


async def test_the_result_is_deterministic(reg, engine):
    engine(script_line(KBGVT, KBGVT_LINE, 300, alternative_cp=-200))
    first, _ = await call(reg, KBGVT, "Qxe7+")
    second, _ = await call(reg, KBGVT, "Qxe7+")
    assert first.output == second.output
