import json

import chess
import pytest
from pydantic import ValidationError

from app.tools.schemas import (
    FEN,
    MoveText,
    PositionRef,
    ToolError,
    ToolInput,
    ToolInputError,
    ToolResult,
    UciMove,
    parse_move,
)

START = chess.STARTING_FEN
AFTER_E4 = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"


class Args(ToolInput):
    fen: FEN
    move: UciMove | None = None


def test_fen_is_stripped_and_normalised():
    # No black pawn can take en passant on e3, so the canonical FEN drops the square.
    args = Args(fen="  rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1 ")
    assert args.fen == AFTER_E4


def test_malformed_fen_is_rejected():
    with pytest.raises(ValidationError, match="malformed FEN"):
        Args(fen="not a fen")


@pytest.mark.parametrize(
    "fen",
    [
        "8/8/8/8/8/8/8/K7 w - - 0 1",  # no black king
        "4k3/8/8/8/8/8/4R3/4K3 w - - 0 1",  # black is in check but it's white to move
    ],
)
def test_impossible_position_is_rejected(fen):
    with pytest.raises(ValidationError, match="impossible position"):
        Args(fen=fen)


def test_missing_king_is_named():
    with pytest.raises(ValidationError, match="missing_king"):
        Args(fen="8/8/8/8/8/8/8/K7 w - - 0 1")


@pytest.mark.parametrize(("move", "expected"), [("g1f3", "g1f3"), (" E7E8Q ", "e7e8q")])
def test_uci_move_is_accepted(move, expected):
    assert Args(fen=START, move=move).move == expected


@pytest.mark.parametrize("move", ["Nf3", "e2e9", "e7e8k", "0000", ""])
def test_bad_uci_move_is_rejected(move):
    with pytest.raises(ValidationError):
        Args(fen=START, move=move)


def test_unknown_argument_is_rejected():
    with pytest.raises(ValidationError, match="Extra inputs"):
        Args(fen=START, depth=20)


def test_schema_forbids_extra_arguments_and_describes_fen():
    schema = Args.model_json_schema()
    assert schema["additionalProperties"] is False
    assert "FEN" in schema["properties"]["fen"]["description"]


def test_position_ref_from_board():
    board = chess.Board()
    board.push_san("e4")
    ref = PositionRef.from_board(board)
    assert ref.fen == AFTER_E4
    assert ref.side_to_move == "black"
    assert ref.pos is None


def test_tool_result_content():
    ok = ToolResult(name="t", output={"a": 1})
    assert ok.ok
    assert json.loads(ok.content()) == {"a": 1}

    failed = ToolResult(name="t", error=ToolError(code="timeout", message="slow"))
    assert not failed.ok
    assert json.loads(failed.content()) == {
        "error": {"code": "timeout", "message": "slow", "details": {}}
    }


# MoveText and parse_move

CASTLING_READY = "r3k2r/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w KQkq - 0 1"
PROMOTION = "8/4P1k1/8/8/8/8/8/4K3 w - - 0 1"


class MoveArgs(ToolInput):
    move: MoveText


@pytest.mark.parametrize(
    ("fen", "text", "uci"),
    [
        (START, "Nf3", "g1f3"),
        (START, "g1f3", "g1f3"),
        (START, " G1F3 ", "g1f3"),
        (START, "e4", "e2e4"),
        (START, "Nf3+", "g1f3"),  # a wrong check sign is tolerated, as python-chess does
        (START, "Nf3!?", "g1f3"),
        (CASTLING_READY, "O-O", "e1g1"),
        (CASTLING_READY, "0-0-0", "e1c1"),
        (CASTLING_READY, "e1g1", "e1g1"),
        (PROMOTION, "e8=Q", "e7e8q"),
        (PROMOTION, "e7e8n", "e7e8n"),
    ],
)
def test_parse_move_accepts_san_and_uci(fen, text, uci):
    assert parse_move(chess.Board(fen), text).uci() == uci


@pytest.mark.parametrize("text", ["Nf6", "e2e5", "Ke2", "nf3", "0000", "--", "Zz9"])
def test_parse_move_refuses_illegal_moves_and_lists_legal_ones(text):
    with pytest.raises(ToolInputError) as info:
        parse_move(chess.Board(START), text)
    assert info.value.code == "illegal_move"
    assert len(info.value.details["legal_moves"]) == 20
    assert "Nf3" in info.value.details["legal_moves"]


def test_move_text_is_stripped_and_described():
    assert MoveArgs(move="  Nf3 ").move == "Nf3"
    assert "SAN" in MoveArgs.model_json_schema()["properties"]["move"]["description"]
    with pytest.raises(ValidationError):
        MoveArgs(move="x" * 13)
