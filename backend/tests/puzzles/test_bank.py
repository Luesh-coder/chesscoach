import random
from dataclasses import replace
from pathlib import Path

import chess
import pytest
from sqlalchemy import text

import app.puzzles.bank as bank_module
import app.tools.puzzles  # noqa: F401  (registers the tool)
from app.db import make_sessionmaker, set_sessionmaker
from app.models import Puzzle
from app.puzzles.bank import puzzle_start, sample_puzzles
from app.puzzles.importer import import_records, open_dump, read_records
from app.puzzles.themes import LICHESS_THEMES
from app.tools.context import TurnContext
from app.tools.registry import ToolRegistry, registry

SAMPLE = Path(__file__).parents[1] / "fixtures" / "puzzles_sample.csv"


def sample_records():
    with open_dump(SAMPLE) as stream:
        return list(read_records(stream))


def test_sample_themes_are_known():
    for record in sample_records():
        assert set(record.themes) <= set(LICHESS_THEMES), record.id


def test_puzzle_start_plays_the_setup_move():
    start = puzzle_start(Puzzle(id="t0002", fen="r2k4/8/8/1N6/8/8/8/4K3 b - - 0 1",
                                moves=["d8e8", "b5c7", "e8d7", "c7a8"]))  # fmt: skip
    assert start.board.fen() == "r3k3/8/8/1N6/8/8/8/4K3 w - - 1 2"
    assert start.board.turn == chess.WHITE
    assert start.last_move_san == "Ke8"
    assert start.solution_san == ["Nc7+", "Kd7", "Nxa8"]


def test_puzzle_start_refuses_moves_that_do_not_fit():
    with pytest.raises(ValueError):
        puzzle_start(Puzzle(id="bad", fen=chess.STARTING_FEN, moves=["e2e4", "e2e4"]))


# Sampling (Postgres)


@pytest.fixture
async def bank(db_engine, db_session):
    weak = replace(sample_records()[2], id="t0005", popularity=10)  # well below MIN_POPULARITY
    await import_records(db_engine, [*sample_records(), weak])
    return db_session


async def ids(session, **query) -> set[str]:
    return {p.id for p in await sample_puzzles(session, **query)}


@pytest.mark.db
async def test_every_theme_must_match(bank):
    assert await ids(bank, themes=["fork"], rating_min=400, rating_max=3000, n=5) == {"t0002"}
    assert await ids(bank, themes=["mate", "opening"], rating_min=400, rating_max=3000, n=5) == {
        "t0004"
    }
    assert await ids(bank, themes=["fork", "mate"], rating_min=400, rating_max=3000, n=5) == set()


@pytest.mark.db
async def test_rating_range(bank):
    assert await ids(bank, themes=["mateIn1"], rating_min=400, rating_max=3000, n=5) == {
        "t0001",
        "t0004",
    }
    assert await ids(bank, themes=["mateIn1"], rating_min=600, rating_max=700, n=5) == {"t0001"}


@pytest.mark.db
async def test_quality_filter_and_exclusions(bank):
    hanging = await ids(bank, themes=["hangingPiece"], rating_min=400, rating_max=3000, n=5)
    assert hanging == {"t0003"}  # t0005 is the same puzzle with low popularity
    endgames = await ids(
        bank, themes=["endgame"], rating_min=400, rating_max=3000, n=5, exclude_ids=["t0001"]
    )
    assert endgames == {"t0002", "t0003"}


@pytest.mark.db
@pytest.mark.parametrize("seed", range(5))
async def test_sampling_wraps_around_to_fill_n(bank, seed):
    found = await sample_puzzles(
        bank, themes=["endgame"], rating_min=400, rating_max=3000, n=3, rng=random.Random(seed)
    )
    assert {p.id for p in found} == {"t0001", "t0002", "t0003"}
    assert len(found) == 3


@pytest.mark.db
@pytest.mark.parametrize("seed", range(5))
async def test_every_sampling_path_picks_the_same_puzzles(bank, monkeypatch, seed):
    """The probe (few matches) and the full walk (many) agree for the same random point."""
    query = dict(themes=["endgame"], rating_min=400, rating_max=3000, n=2)
    probed = await sample_puzzles(bank, **query, rng=random.Random(seed))
    monkeypatch.setattr(bank_module, "PROBE_LIMIT", 1)  # every probe is "too many": walk
    walked = await sample_puzzles(bank, **query, rng=random.Random(seed))
    assert [p.id for p in walked] == [p.id for p in probed]
    assert len(walked) == 2


@pytest.mark.db
async def test_planner_settings_do_not_leak(bank):
    async def settings():
        names = ("enable_seqscan", "enable_indexscan", "enable_bitmapscan", "work_mem")
        return [(await bank.execute(text(f"SHOW {name}"))).scalar_one() for name in names]

    before = await settings()
    await sample_puzzles(bank, themes=["fork"], rating_min=400, rating_max=3000, n=1)
    assert await settings() == before


# The tool (Postgres)


@pytest.fixture
async def reg(bank, db_engine):
    set_sessionmaker(make_sessionmaker(db_engine))
    test_registry = ToolRegistry()
    test_registry.register(registry.get("find_puzzles"))
    yield test_registry
    set_sessionmaker(None)


@pytest.mark.db
async def test_tool_returns_the_solvers_position_and_solution(reg):
    ctx = TurnContext()
    result = await reg.call(
        "find_puzzles", {"themes": ["fork"], "rating_min": 1000, "rating_max": 1400}, ctx
    )
    assert result.ok, result.error
    [puzzle] = result.output["puzzles"]
    assert puzzle["id"] == "t0002"
    assert puzzle["rating"] == 1180
    assert puzzle["last_move"] == "Ke8"
    assert puzzle["solution"] == ["Nc7+", "Kd7", "Nxa8"]
    assert puzzle["game_url"] == "https://lichess.org/bcdefghi/black#80"
    assert puzzle["position"]["side_to_move"] == "white"
    assert ctx.fen(puzzle["position"]["pos"]) == puzzle["position"]["fen"]


@pytest.mark.db
async def test_tool_with_no_matches_returns_an_empty_list(reg):
    result = await reg.call(
        "find_puzzles",
        {"themes": ["zugzwang"], "rating_min": 400, "rating_max": 3300},
        TurnContext(),
    )
    assert result.ok
    assert result.output == {"puzzles": []}


@pytest.mark.db
@pytest.mark.parametrize(
    "args",
    [
        {"themes": ["forks"], "rating_min": 400, "rating_max": 3000},
        {"themes": [], "rating_min": 400, "rating_max": 3000},
        {"themes": ["fork"], "rating_min": 2000, "rating_max": 1000},
        {"themes": ["fork"], "rating_min": 400, "rating_max": 3000, "n": 50},
    ],
)
async def test_tool_rejects_bad_arguments(reg, args):
    result = await reg.call("find_puzzles", args, TurnContext())
    assert result.error.code == "invalid_arguments"
