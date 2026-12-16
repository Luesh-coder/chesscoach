"""The engine tools' logic against a scripted pool: no Stockfish needed."""

import chess
import pytest
from chess.engine import Cp, Mate, PovScore

import app.tools.engine.tools  # noqa: F401  (registers the tools)
from app.tools.context import TurnContext
from app.tools.engine.pool import set_engine_pool
from app.tools.engine.winpct import win_pct_from_cp
from app.tools.registry import ToolRegistry, registry

START = chess.STARTING_FEN
AFTER_E4 = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
AFTER_E4_D5 = "rnbqkbnr/ppp1pppp/8/3p4/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"
BACK_RANK = "6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1"
FOOLS_MATE = "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3"
STALEMATE = "7k/5Q2/6K1/8/8/8/8/8 b - - 0 1"


class FakePool:
    """Answers searches from a script: ``{None: lines, "e2e4": lines}``.

    The key is the move a search is restricted to (``None`` for an unrestricted search), and
    each line is ``(score relative to the side to move, [uci moves])``, as an engine reports.
    """

    def __init__(self) -> None:
        self.script: dict[str | None, list[tuple[object, list[str]]]] = {}
        self.calls: list[dict] = []

    async def analyse(self, board, *, depth, multipv=1, root_moves=None):
        moves = [m.uci() for m in root_moves] if root_moves is not None else None
        self.calls.append({"fen": board.fen(), "depth": depth, "multipv": multipv, "moves": moves})
        lines = self.script[moves[0] if moves else None][:multipv]
        return [
            {
                "score": PovScore(score, board.turn),
                "pv": [chess.Move.from_uci(u) for u in pv],
                "depth": depth,
            }
            for score, pv in lines
        ]


@pytest.fixture
def pool():
    fake = FakePool()
    set_engine_pool(fake)
    yield fake
    set_engine_pool(None)


@pytest.fixture
def reg():
    test_registry = ToolRegistry()
    test_registry.register(registry.get("analyze_position"))
    test_registry.register(registry.get("evaluate_move"))
    return test_registry


async def call(reg, name, fen, **args):
    result = await reg.call(name, {"fen": fen, **args}, TurnContext.start(initial_fen=fen))
    return result


# analyze_position


async def test_lines_are_reported_from_whites_point_of_view(reg, pool):
    pool.script[None] = [(Cp(50), ["e7e5", "g1f3", "b8c6"]), (Cp(20), ["c7c5", "g1f3"])]
    result = await call(reg, "analyze_position", AFTER_E4)

    assert result.ok, result.error
    out = result.output
    assert out["position"] == {"pos": 1, "fen": AFTER_E4, "side_to_move": "black"}
    assert out["depth"] == 18
    assert out["game_over"] is None
    best = out["lines"][0]
    assert best["rank"] == 1
    assert (best["move"], best["uci"]) == ("e5", "e7e5")
    assert best["pv"] == ["e5", "Nf3", "Nc6"]
    # +0.50 for Black, the side to move, is -0.50 in standard notation.
    assert best["eval"]["text"] == "-0.50"
    assert best["eval"]["cp"] == -50
    assert best["eval"]["mate"] is None
    assert best["eval"]["win_pct"]["black"] == round(win_pct_from_cp(50), 1)
    assert best["eval"]["win_pct"]["white"] + best["eval"]["win_pct"]["black"] == 100
    assert [line["move"] for line in out["lines"]] == ["e5", "c5"]
    assert pool.calls == [{"fen": AFTER_E4, "depth": 18, "multipv": 3, "moves": None}]


async def test_depth_and_multipv_are_passed_through(reg, pool):
    pool.script[None] = [(Cp(30), ["e2e4"])]
    result = await call(reg, "analyze_position", START, depth=12, multipv=1)
    assert result.ok
    assert pool.calls[0]["depth"] == 12
    assert pool.calls[0]["multipv"] == 1


async def test_depth_is_bounded(reg, pool):
    result = await call(reg, "analyze_position", START, depth=40)
    assert result.error.code == "invalid_arguments"
    assert pool.calls == []


async def test_level_eval_and_mates_have_standard_text(reg, pool):
    pool.script[None] = [(Cp(0), ["e2e4"])]
    level = await call(reg, "analyze_position", START, multipv=1)
    assert level.output["lines"][0]["eval"]["text"] == "0.00"

    pool.script[None] = [(Mate(1), ["a1a8"])]
    white_mates = await call(reg, "analyze_position", BACK_RANK, multipv=1)
    eval_ = white_mates.output["lines"][0]["eval"]
    assert (eval_["text"], eval_["mate"], eval_["cp"]) == ("#1", 1, None)
    assert eval_["win_pct"] == {"white": 100.0, "black": 0.0}
    assert white_mates.output["lines"][0]["move"] == "Ra8#"


async def test_black_mating_is_negative(reg, pool):
    pool.script[None] = [(Mate(1), ["a8a1"])]
    fen = "r5k1/5ppp/8/8/8/8/5PPP/6K1 b - - 0 1"
    eval_ = (await call(reg, "analyze_position", fen, multipv=1)).output["lines"][0]["eval"]
    assert (eval_["text"], eval_["mate"]) == ("#-1", -1)
    assert eval_["win_pct"] == {"white": 0.0, "black": 100.0}


async def test_long_lines_are_cut(reg, pool):
    moves = "e2e4 e7e5 g1f3 b8c6 f1c4 f8c5 c2c3 g8f6 d2d3 d7d6 e1g1 e8g8".split()
    pool.script[None] = [(Cp(30), moves)]
    result = await call(reg, "analyze_position", START, multipv=1)
    assert result.output["lines"][0]["pv"] == [
        "e4", "e5", "Nf3", "Nc6", "Bc4", "Bc5", "c3", "Nf6",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("fen", "termination", "winner"),
    [
        (FOOLS_MATE, "checkmate", "black"),
        (STALEMATE, "stalemate", None),
        ("8/8/8/4k3/8/8/8/4K3 w - - 0 1", "insufficient_material", None),
    ],
)
async def test_finished_games_never_reach_the_engine(reg, pool, fen, termination, winner):
    result = await call(reg, "analyze_position", fen)
    assert result.ok
    assert result.output["game_over"] == {"termination": termination, "winner": winner}
    assert result.output["lines"] == []
    assert result.output["depth"] is None
    assert pool.calls == []


# evaluate_move


async def test_best_move(reg, pool):
    pool.script[None] = [(Cp(30), ["e2e4", "e7e5"])]
    pool.script["e2e4"] = [(Cp(25), ["e2e4", "c7c5"])]
    result = await call(reg, "evaluate_move", START, move="e4")

    out = result.output
    assert out["classification"] == "best"
    assert out["is_best"] is True
    assert out["win_pct_drop"] == 0.0
    assert out["mover_win_pct_before"] == out["mover_win_pct_after"]
    assert out["eval_after"] == out["eval_before"]
    assert out["refutation"] is None
    assert out["best_line"] == ["e4", "e5"]
    assert sorted(c["moves"] or [] for c in pool.calls) == [[], ["e2e4"]]


@pytest.mark.parametrize("move", ["Qg4", "d1g4", "Qg4??"])
async def test_blunder_with_refutation(reg, pool, move):
    pool.script[None] = [(Cp(40), ["e4d5", "d8d5", "b1c3"])]
    pool.script["d1g4"] = [(Cp(-850), ["d1g4", "c8g4", "g1f3"])]
    result = await call(reg, "evaluate_move", AFTER_E4_D5, move=move)

    assert result.ok, result.error
    out = result.output
    assert (out["move"], out["uci"], out["mover"]) == ("Qg4", "d1g4", "white")
    assert out["classification"] == "blunder"
    assert out["is_best"] is False
    assert out["missed_mate"] is False
    assert out["mover_win_pct_before"] == round(win_pct_from_cp(40), 1)
    assert out["mover_win_pct_after"] == round(win_pct_from_cp(-850), 1)
    assert out["win_pct_drop"] == round(out["mover_win_pct_before"] - out["mover_win_pct_after"], 1)
    assert out["eval_before"]["text"] == "+0.40"
    assert out["eval_after"]["text"] == "-8.50"
    assert (out["best_move"], out["best_line"]) == ("exd5", ["exd5", "Qxd5", "Nc3"])
    assert out["refutation"] == ["Bxg4", "Nf3"]
    # The board before is pos 1 (the session board); the board after the move gets pos 2.
    assert out["position"]["pos"] == 1
    assert out["position_after"]["pos"] == 2
    assert out["position_after"]["side_to_move"] == "black"


async def test_small_drop_is_good_without_refutation(reg, pool):
    pool.script[None] = [(Cp(40), ["e4d5", "d8d5"])]
    pool.script["b1c3"] = [(Cp(20), ["b1c3", "d5e4"])]
    out = (await call(reg, "evaluate_move", AFTER_E4_D5, move="Nc3")).output
    assert out["classification"] == "good"
    assert 0 < out["win_pct_drop"] < 5
    assert out["refutation"] is None


async def test_drop_is_from_the_movers_point_of_view(reg, pool):
    # Black to move; the engine reports scores for Black.
    pool.script[None] = [(Cp(-20), ["c7c5", "g1f3"])]
    pool.script["e7e5"] = [(Cp(-160), ["e7e5", "g1f3"])]
    out = (await call(reg, "evaluate_move", AFTER_E4, move="e5")).output
    assert out["mover"] == "black"
    assert out["mover_win_pct_before"] == round(win_pct_from_cp(-20), 1)
    assert out["mover_win_pct_after"] == round(win_pct_from_cp(-160), 1)
    assert out["classification"] == "mistake"
    assert out["eval_before"]["text"] == "+0.20"  # White's point of view
    assert out["refutation"] == ["Nf3"]


async def test_missed_mate_is_flagged(reg, pool):
    pool.script[None] = [(Mate(1), ["a1a8"])]
    pool.script["h2h3"] = [(Cp(1000), ["h2h3", "h7h6"])]
    out = (await call(reg, "evaluate_move", BACK_RANK, move="h3")).output
    assert out["missed_mate"] is True
    assert out["win_pct_drop"] == 2.5  # 100 -> 97.5: small, but losing a forced mate
    assert out["classification"] == "inaccuracy"
    assert out["best_move"] == "Ra8#"
    assert out["refutation"] == ["h6"]


# Brilliant moves: the Greek gift, Bxh7+ Kxh7 Ng5+, gives up a bishop for a pawn.

GREEK_GIFT = "r1bq1rk1/pppn1ppp/4p3/3pP3/1b1P4/2NB1N2/PPP2PPP/R1BQK2R w KQ - 0 8"
SAC_LINE = ["d3h7", "g8h7", "f3g5"]
QUIET_LINE = ["c1d2", "b4c3"]


def script_greek_gift(pool, *, sac, quiet, sac_is_best=True):
    """Script the best-move search (multipv 2) and the searches restricted to each move."""
    sac_line, quiet_line = (Cp(sac), SAC_LINE), (Cp(quiet), QUIET_LINE)
    pool.script[None] = [sac_line, quiet_line] if sac_is_best else [quiet_line, sac_line]
    pool.script["d3h7"] = [sac_line]
    pool.script["c1d2"] = [quiet_line]


async def test_sound_sacrifice_is_brilliant(reg, pool):
    script_greek_gift(pool, sac=250, quiet=30)
    out = (await call(reg, "evaluate_move", GREEK_GIFT, move="Bxh7+")).output
    assert out["classification"] == "brilliant"
    assert out["is_best"] is True
    assert out["sacrifice"] == {"points": 2, "squares": ["h7"], "accepted": True}
    assert out["alternative"] == {
        "move": "Bd2",
        "mover_win_pct": round(win_pct_from_cp(30), 1),
        "line": ["Bd2", "Bxc3"],
    }
    assert out["only_move"] is True  # 70.6% against 51.7%
    assert [c["multipv"] for c in pool.calls if c["moves"] is None] == [2]


async def test_nearly_best_sacrifice_is_still_brilliant(reg, pool):
    script_greek_gift(pool, sac=245, quiet=255, sac_is_best=False)
    out = (await call(reg, "evaluate_move", GREEK_GIFT, move="Bxh7+")).output
    assert out["is_best"] is False
    assert 0 < out["win_pct_drop"] < 2
    assert out["classification"] == "brilliant"
    assert out["alternative"]["move"] == "Bd2"  # the engine's best is the strongest other move
    assert out["only_move"] is False


@pytest.mark.parametrize(
    ("sac", "quiet", "sac_is_best", "label"),
    [
        (-200, 30, False, "blunder"),  # unsound
        (900, 700, True, "best"),  # completely winning anyway: Bd2 scores 93%
        (-50, -300, True, "best"),  # the best move, but the mover is worse afterwards
    ],
)
async def test_sacrifices_that_are_not_brilliant(reg, pool, sac, quiet, sac_is_best, label):
    script_greek_gift(pool, sac=sac, quiet=quiet, sac_is_best=sac_is_best)
    out = (await call(reg, "evaluate_move", GREEK_GIFT, move="Bxh7+")).output
    assert out["classification"] == label
    assert out["sacrifice"]["points"] == 2


async def test_best_move_without_a_sacrifice_is_not_brilliant(reg, pool):
    script_greek_gift(pool, sac=30, quiet=250, sac_is_best=False)
    out = (await call(reg, "evaluate_move", GREEK_GIFT, move="Bd2")).output
    assert out["classification"] == "best"
    assert out["sacrifice"] is None
    assert out["alternative"]["move"] == "Bxh7+"


async def test_illegal_move_lists_legal_moves(reg, pool):
    result = await call(reg, "evaluate_move", START, move="Nf6")
    assert result.error.code == "illegal_move"
    assert "Nf3" in result.error.details["legal_moves"]
    assert pool.calls == []


async def test_no_move_to_judge_when_the_game_is_over(reg, pool):
    result = await call(reg, "evaluate_move", FOOLS_MATE, move="e4")
    assert result.error.code == "game_over"
    assert result.error.details == {"termination": "checkmate"}
    assert pool.calls == []


async def test_without_a_pool_the_model_sees_an_internal_error(reg):
    result = await call(reg, "analyze_position", START)
    assert result.error.code == "internal_error"
