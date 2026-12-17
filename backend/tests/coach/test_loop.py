"""The Ask loop with a scripted Claude and a fake engine."""

import asyncio
import itertools
import json

import chess
import pytest
from sqlalchemy import func, select

from app.coach import loop
from app.coach.levels import Level
from app.coach.llm import FakeLLM, LLMResponse, tool_use_response
from app.coach.loop import FALLBACK, AskTurn, GameContext, ask_flow
from app.coach.prompts import PROMPT_VERSION
from app.coach.quota import MemoryTurnQuota
from app.models import CoachMessage, CoachSession, LlmUsage
from tests.games.fakes import FlatAnalyser, make_game

pytestmark = pytest.mark.db

START = chess.Board().fen()
GOOD = "The engine likes [[move:a3|pos:1]] here: it keeps White at 50%."
BAD = "[[move:Nf3|pos:1]] wins: White is at 90%."


def replies(*answers):
    stream = itertools.chain(answers, itertools.repeat(answers[-1]))
    return lambda request: next(stream)


@pytest.fixture
def game():
    return GameContext(start_fen=START, moves_san=[], user_color="white")


async def ask(services, game, question="What should I play?", **kwargs):
    turn = AskTurn(services, game, question, Level.from_sources(1500, None), **kwargs)
    return [e async for e in ask_flow(turn)]


def final(events):
    return next(e.data for e in events if e.name == "text")


async def test_tools_run_together_and_the_checked_answer_comes_with_its_board(
    services, fake_engine, game
):
    fake_engine(FlatAnalyser())
    services.llm = FakeLLM(
        replies(
            tool_use_response(
                ("t1", "analyze_position", {"fen": START, "multipv": 1}),
                ("t2", "show_on_board", {"pos": 1, "arrows": [{"from": "a2", "to": "a3"}]}),
                ("t3", "evaluate_move", {"fen": START, "move": "Ke3"}),
            ),
            GOOD,
        )
    )
    events = await ask(services, game)

    assert [e.name for e in events][-2:] == ["ui_event", "text"]
    assert final(events) == {"text": GOOD, "check_status": "passed", "positions": {"1": START}}
    board = next(e.data for e in events if e.name == "ui_event")
    assert (board["fen"], board["arrows"]) == (START, [{"from": "a2", "to": "a3"}])
    statuses = [e.data["text"] for e in events if e.name == "status"]
    assert statuses[0] == "Thinking" and "Analysing the position" in statuses

    second = services.llm.requests[1]
    results = second.messages[-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2", "t3"]
    assert results[2]["is_error"] and "illegal_move" in results[2]["content"]
    assert "is_error" not in results[0]
    assert second.messages[-2]["role"] == "assistant"
    tools = [t["name"] for t in second.tools]
    assert "show_on_board" in tools and "find_puzzles" not in tools
    assert "<question>\nWhat should I play?" in services.llm.requests[0].messages[0]["content"]


async def test_a_failing_answer_is_repaired_once_then_replaced(services, fake_engine, game):
    fake_engine(FlatAnalyser())
    tool = tool_use_response(("t1", "analyze_position", {"fen": START, "multipv": 1}))
    services.llm = FakeLLM(replies(tool, BAD, GOOD))
    events = await ask(services, game)
    assert final(events)["check_status"] == "repaired"
    repair = services.llm.requests[2].messages[-1]["content"]
    assert "90%" in repair

    services.llm = FakeLLM(
        replies(
            tool_use_response(("t1", "show_on_board", {"pos": 1, "highlights": ["e4"]})),
            BAD,
        )
    )
    events = await ask(services, game)
    assert final(events) == {
        "text": FALLBACK,
        "check_status": "template",
        "positions": {"1": START},
    }
    assert not [e for e in events if e.name == "ui_event"]  # the board went with the answer


async def test_the_turn_is_bounded(services, fake_engine, game, monkeypatch):
    analyser = fake_engine(FlatAnalyser())
    services.llm = FakeLLM(
        replies(tool_use_response(("t", "analyze_position", {"fen": START, "multipv": 1})))
    )
    events = await ask(services, game)
    assert final(events)["text"] == FALLBACK
    assert len(services.llm.requests) == loop.MAX_REQUESTS
    assert len(analyser.calls) <= loop.MAX_TOOL_CALLS
    budget = services.llm.requests[-1].messages[-1]["content"][0]["content"]
    assert "budget_exhausted" in budget

    class SlowLLM(FakeLLM):
        async def complete(self, request):
            await asyncio.sleep(1)

    monkeypatch.setattr(loop, "TURN_TIMEOUT_S", 0.05)
    services.llm = SlowLLM()
    events = await ask(services, game)
    assert final(events)["text"] == loop.TIMED_OUT


async def test_refusals_and_the_daily_limit(services, game):
    services.llm = FakeLLM(replies(LLMResponse(content=[], stop_reason="refusal", model="fake")))
    assert final(await ask(services, game))["text"] == loop.REFUSED

    services.quota = MemoryTurnQuota(limit=0)
    services.llm = FakeLLM()
    assert final(await ask(services, game))["text"] == loop.DAILY_LIMIT
    assert services.llm.requests == []


async def test_bad_board_calls_go_back_as_errors(services, game):
    services.llm = FakeLLM(
        replies(
            tool_use_response(
                ("t1", "show_on_board", {"pos": 7}),
                ("t2", "show_on_board", {"pos": 1, "highlights": ["z9"]}),
            ),
            "Look at the centre.",
        )
    )
    events = await ask(services, game)
    results = services.llm.requests[1].messages[-1]["content"]
    assert all(r["is_error"] for r in results)
    assert final(events)["check_status"] == "passed"


async def test_the_turn_is_stored(services, fake_engine, game):
    fake_engine(FlatAnalyser())
    async with services.sessionmaker() as session:
        game_id = await make_game(session)
        from app.models import Game

        user_id = (await session.get(Game, game_id)).user_id
        coach_session = CoachSession(user_id=user_id, mode="sparring", game_id=game_id, state={})
        session.add(coach_session)
        await session.commit()
        session_id = coach_session.id

    services.llm = FakeLLM(
        replies(tool_use_response(("t1", "analyze_position", {"fen": START, "multipv": 1})), GOOD)
    )
    history = [
        {"role": "user", "content": "Is e4 good?"},
        {"role": "assistant", "content": "Yes."},
    ]
    await ask(services, game, user_id=user_id, session_id=session_id, history=history)
    assert services.llm.requests[0].messages[:2] == history

    async with services.sessionmaker() as session:
        rows = list(
            await session.scalars(
                select(CoachMessage)
                .where(CoachMessage.session_id == session_id)
                .order_by(CoachMessage.id)
            )
        )
        usage = await session.scalar(select(func.count()).select_from(LlmUsage))
    assert [(r.kind, r.tool_name) for r in rows] == [
        ("tool_call", "analyze_position"),
        ("text", None),
    ]
    assert rows[0].tool_result["is_error"] is False
    assert (rows[1].content, rows[1].check_status, rows[1].prompt_version) == (
        GOOD,
        "passed",
        PROMPT_VERSION,
    )
    assert usage == 2
    json.dumps(rows[0].tool_result)  # stored as plain JSON
