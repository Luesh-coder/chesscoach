"""The engine tools against real Stockfish, on the known positions in fixtures/positions.yaml."""

from pathlib import Path

import pytest
import yaml

import app.tools.engine.tools  # noqa: F401  (registers the tools)
from app.tools.cache import InMemoryToolCache
from app.tools.context import TurnContext
from app.tools.engine.pool import set_engine_pool
from app.tools.registry import ToolRegistry, registry

CASES = yaml.safe_load((Path(__file__).parents[2] / "fixtures" / "positions.yaml").read_text())
ANALYSIS_CASES = [case for case in CASES if "move" not in case]
MOVE_CASES = [case for case in CASES if "move" in case]


def make_registry(**kwargs) -> ToolRegistry:
    test_registry = ToolRegistry(**kwargs)
    test_registry.register(registry.get("analyze_position"))
    test_registry.register(registry.get("evaluate_move"))
    return test_registry


@pytest.fixture
async def reg(engine_pool):
    set_engine_pool(engine_pool)
    yield make_registry()
    set_engine_pool(None)


def test_fixture_cases_are_well_formed():
    ids = [case["id"] for case in CASES]
    assert len(ids) == len(set(ids))
    assert all(case.get("expect") for case in CASES)


@pytest.mark.engine
@pytest.mark.parametrize("case", ANALYSIS_CASES, ids=lambda case: case["id"])
async def test_analysis_matches_known_facts(reg, case):
    fen, expect = case["fen"], case["expect"]
    result = await reg.call("analyze_position", {"fen": fen}, TurnContext.start(initial_fen=fen))
    assert result.ok, result.error
    out = result.output

    if "game_over" in expect:
        assert out["game_over"] == expect["game_over"]
        assert out["lines"] == []
        return
    assert out["game_over"] is None
    assert out["depth"] >= 10
    best = out["lines"][0]
    if "best_move" in expect:
        assert best["move"] == expect["best_move"]
    if "mate" in expect:
        assert best["eval"]["mate"] == expect["mate"]
    if "cp_range" in expect:
        low, high = expect["cp_range"]
        assert best["eval"]["cp"] is not None and low <= best["eval"]["cp"] <= high


@pytest.mark.engine
@pytest.mark.parametrize("case", MOVE_CASES, ids=lambda case: case["id"])
async def test_move_judgement_matches_known_facts(reg, case):
    fen, expect = case["fen"], case["expect"]
    result = await reg.call(
        "evaluate_move", {"fen": fen, "move": case["move"]}, TurnContext.start(initial_fen=fen)
    )
    assert result.ok, result.error
    out = result.output

    if "classification" in expect:
        assert out["classification"] in expect["classification"], out
    if "best_move" in expect:
        assert out["best_move"] == expect["best_move"]
    if "missed_mate" in expect:
        assert out["missed_mate"] is expect["missed_mate"]
    if "refutation_starts" in expect:
        assert out["refutation"] and out["refutation"][0] == expect["refutation_starts"], out
    assert out["position"]["pos"] == 1
    assert out["position_after"]["pos"] == 2


@pytest.mark.engine
async def test_repeat_call_is_served_from_the_cache(engine_pool):
    set_engine_pool(engine_pool)
    try:
        cached_registry = make_registry(
            cache=InMemoryToolCache(), cache_namespace=engine_pool.fingerprint
        )
        args = {"fen": CASES[0]["fen"], "move": "e4"}
        first = await cached_registry.call("evaluate_move", args, TurnContext())
        second = await cached_registry.call("evaluate_move", args, TurnContext())
    finally:
        set_engine_pool(None)

    assert first.ok and not first.cached
    assert second.cached
    assert second.output == first.output
