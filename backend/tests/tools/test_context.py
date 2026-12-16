import chess
import pytest

from app.tools.context import TurnContext
from app.tools.schemas import ToolInputError

START = chess.STARTING_FEN


def test_positions_get_stable_ids_from_one():
    ctx = TurnContext()
    board = chess.Board()
    board.push_san("e4")

    assert ctx.register_position(START) == 1
    assert ctx.register_position(board) == 2
    assert ctx.register_position(START) == 1
    assert ctx.positions == {1: START, 2: board.fen()}


def test_equivalent_fens_share_an_id():
    ctx = TurnContext()
    a = ctx.register_position("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1")
    b = ctx.register_position("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1")
    assert a == b == 1


def test_start_makes_the_session_board_pos_1():
    ctx = TurnContext.start(initial_fen=START, session_id="s1", max_tool_calls=3)
    assert ctx.fen(1) == START
    assert ctx.session_id == "s1"
    assert ctx.max_tool_calls == 3


def test_board_is_a_copy():
    ctx = TurnContext.start(initial_fen=START)
    board = ctx.board(1)
    board.push_san("e4")
    assert ctx.fen(1) == START


@pytest.mark.parametrize("pos", [0, 2, -1])
def test_unknown_position_is_a_tool_input_error(pos):
    ctx = TurnContext.start(initial_fen=START)
    with pytest.raises(ToolInputError) as info:
        ctx.board(pos)
    assert info.value.code == "unknown_position"
    assert info.value.details == {"known": [1]}


def test_call_budget():
    ctx = TurnContext(max_tool_calls=2)
    assert ctx.try_reserve_call()
    assert ctx.try_reserve_call()
    assert not ctx.try_reserve_call()
    assert ctx.calls_remaining == 0


def test_allowed_tools():
    assert TurnContext().allows("anything")
    ctx = TurnContext(allowed_tools=frozenset({"analyze_position"}))
    assert ctx.allows("analyze_position")
    assert not ctx.allows("find_puzzles")
