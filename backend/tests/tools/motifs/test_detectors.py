from pathlib import Path

import chess
import pytest
import yaml

import app.tools.motifs.tool  # noqa: F401  (registers the tool)
from app.tools.context import TurnContext
from app.tools.motifs import DETECTED_THEMES, detect
from app.tools.registry import ToolRegistry, registry

CASES = yaml.safe_load((Path(__file__).parents[2] / "fixtures" / "motifs.yaml").read_text())


def run(case) -> list:
    board = chess.Board(case["fen"])
    moves, replay = [], board.copy()
    for san in case["line"]:
        move = replay.parse_san(san)
        moves.append(move)
        replay.push(move)
    return detect(board, moves)


def test_fixture_cases_are_well_formed():
    ids = [case["id"] for case in CASES]
    assert len(ids) == len(set(ids))
    for case in CASES:
        named = set(case.get("expect", {})) | set(case.get("absent", []))
        assert named, case["id"]
        assert named <= DETECTED_THEMES, case["id"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_known_lines(case):
    found = run(case)
    by_theme = {}
    for motif in found:
        by_theme.setdefault(motif.theme, set()).add(motif.ply)
    for theme, ply in case.get("expect", {}).items():
        assert ply in by_theme.get(theme, set()), f"{theme} at ply {ply}: found {found}"
    for theme in case.get("absent", []):
        assert theme not in by_theme, f"unexpected {theme}: {found}"


def test_fork_names_its_targets_most_valuable_first():
    [fork] = [m for m in run(CASES[0]) if m.theme == "fork"]
    assert fork.squares == {"piece": "c7", "targets": ["e8", "a8"]}
    assert fork.by == chess.WHITE
    assert fork.summary == "Nc7+: the knight on c7 attacks the king on e8 and the rook on a8"


# The tool


@pytest.fixture
def reg():
    test_registry = ToolRegistry()
    test_registry.register(registry.get("detect_motifs"))
    return test_registry


async def test_tool_reports_motifs_with_citable_positions(reg):
    fen = "2r3k1/5ppp/8/8/8/8/R4PPP/R5K1 w - - 0 1"
    ctx = TurnContext.start(initial_fen=fen)
    result = await reg.call("detect_motifs", {"fen": fen, "line": ["a2a8", "Rxa8", "Rxa8#"]}, ctx)

    assert result.ok, result.error
    out = result.output
    assert out["line"] == ["Ra8", "Rxa8", "Rxa8#"]
    assert out["ends_in"] == "checkmate"
    assert out["position"]["pos"] == 1
    mate = next(m for m in out["motifs"] if m["theme"] == "backRankMate")
    assert (mate["ply"], mate["move"], mate["by"]) == (3, "Rxa8#", "white")
    # The position before ply 3 got its own id, so the model can cite the mating move.
    assert ctx.fen(mate["position"]["pos"]) == mate["position"]["fen"]
    assert mate["position"]["side_to_move"] == "white"


async def test_tool_reports_which_move_is_illegal(reg):
    fen = chess.STARTING_FEN
    result = await reg.call(
        "detect_motifs", {"fen": fen, "line": ["e4", "e5", "Ke3"]}, TurnContext()
    )
    assert result.error.code == "illegal_move"
    assert result.error.details["ply"] == 3
    assert "Nf3" in result.error.details["legal_moves"]


async def test_tool_reports_stalemate(reg):
    fen = "7k/8/6K1/8/8/8/8/5Q2 w - - 0 1"
    result = await reg.call("detect_motifs", {"fen": fen, "line": ["Qf7"]}, TurnContext())
    assert result.output["ends_in"] == "stalemate"
    assert result.output["motifs"] == []


def test_claimable_themes_are_detected_themes():
    from app.tools.motifs import CLAIMABLE_THEMES, HAND_CHECKED_THEMES

    assert CLAIMABLE_THEMES <= DETECTED_THEMES
    assert HAND_CHECKED_THEMES <= CLAIMABLE_THEMES
    assert {"backRankMate", "skewer", "sacrifice"} <= CLAIMABLE_THEMES
