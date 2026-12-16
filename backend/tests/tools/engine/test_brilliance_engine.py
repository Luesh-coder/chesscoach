"""The brilliant label and deep_analysis against real Stockfish, on fixtures/brilliant.yaml."""

from pathlib import Path

import chess
import pytest
import yaml

import app.tools.deep.tool  # noqa: F401  (registers the tool)
import app.tools.engine.tools  # noqa: F401
from app.tools.context import TurnContext
from app.tools.deep.line import CONTINUITY
from app.tools.engine.pool import set_engine_pool
from app.tools.registry import ToolRegistry, registry

CASES = yaml.safe_load((Path(__file__).parents[2] / "fixtures" / "brilliant.yaml").read_text())
BRILLIANT = [case for case in CASES if case["expect"]["classification"] == ["brilliant"]]


@pytest.fixture
async def reg(engine_pool):
    set_engine_pool(engine_pool)
    test_registry = ToolRegistry()
    test_registry.register(registry.get("evaluate_move"))
    test_registry.register(registry.get("deep_analysis"))
    yield test_registry
    set_engine_pool(None)


async def call(reg, name, case):
    args = {"fen": case["fen"], "move": case["move"]}
    ctx = TurnContext.start(initial_fen=case["fen"])
    result = await reg.call(name, args, ctx)
    return result, ctx


def test_fixture_cases_are_well_formed():
    ids = [case["id"] for case in CASES]
    assert len(ids) == len(set(ids))
    for case in CASES:
        board = chess.Board(case["fen"])
        board.parse_san(case["move"])  # legal
        assert case["expect"]["classification"]


@pytest.mark.engine
@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
async def test_classification(reg, case):
    result, _ = await call(reg, "evaluate_move", case)
    assert result.ok, result.error
    out, expect = result.output, case["expect"]
    assert out["classification"] in expect["classification"], out
    if "sacrifice" in expect:
        points = out["sacrifice"]["points"] if out["sacrifice"] else None
        assert points == expect["sacrifice"]


@pytest.mark.engine
@pytest.mark.parametrize("case", BRILLIANT, ids=lambda case: case["id"])
async def test_deep_analysis(reg, case):
    evaluated, _ = await call(reg, "evaluate_move", case)
    result, ctx = await call(reg, "deep_analysis", case)
    assert result.ok, result.error
    out, expect = result.output, case["expect"]

    # The verdict is evaluate_move's, number for number.
    verdict, judged = out["verdict"], evaluated.output
    for key in ("classification", "is_best", "only_move"):
        assert verdict[key] == judged[key]
    assert verdict["mover_win_pct_before"] == judged["mover_win_pct_before"]
    assert verdict["mover_win_pct_after"] == judged["mover_win_pct_after"]
    assert verdict["alternative"] == judged["alternative"]
    assert out["conversion"]["with_move"] == judged["mover_win_pct_after"]
    assert out["conversion"]["without_move"] < out["conversion"]["with_move"]

    if "payoff" in expect:
        assert out["payoff"]["kind"] == expect["payoff"]
    if "line" in expect:
        assert [p["move"] for p in out["line"]][: len(expect["line"])] == expect["line"]

    # The line replays legally from its cited positions, and no move in it loses ground
    # (CONTINUITY points of win% for the side making it) unless it is the engine's choice.
    line = out["line"]
    for i, ply in enumerate(line):
        board = ctx.board(ply["position"]["pos"])
        assert board.san(board.parse_san(ply["move"])) == ply["move"]
        if i == 0 or ply["is_best"]:
            continue
        before = line[i - 1]["mover_win_pct"]
        mover_moved = ply["by"] == out["mover"]
        cost = before - ply["mover_win_pct"] if mover_moved else ply["mover_win_pct"] - before
        assert cost < CONTINUITY + 2  # numbers from separate searches can drift by 1-2 points
    # The defender losing material is the payoff, never a sacrifice.
    assert not any("sacrifice" in p["motifs"] for p in line if p["by"] != out["mover"])
    assert [m["ply"] for m in out["key_moments"]] == sorted(m["ply"] for m in out["key_moments"])
    assert out["key_moments"][0]["kind"] == "sacrifice"


@pytest.mark.engine
async def test_deep_analysis_is_deterministic(reg):
    case = BRILLIANT[1]
    first, _ = await call(reg, "deep_analysis", case)
    second, _ = await call(reg, "deep_analysis", case)
    assert first.output == second.output


@pytest.mark.engine
async def test_a_later_sacrifice_shows_in_the_line(reg):
    [case] = [c for c in CASES if c["id"] == "lichess_k9M2E_the_sacrifice_comes_later"]
    result, _ = await call(reg, "deep_analysis", case)
    assert result.ok, result.error
    out = result.output
    assert out["sacrifice"] is None
    assert any(
        m["kind"] == "motif" and m["summary"].startswith("Rh8+ gives up the rook")
        for m in out["key_moments"]
    )
    assert out["payoff"]["kind"] == "mate"
