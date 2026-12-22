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
from app.coach.loop import ANSWER_SCHEMA, FALLBACK, AskTurn, GameContext, ask_flow
from app.coach.prompts import PROMPT_VERSION
from app.coach.quota import MemoryTurnQuota
from app.models import CoachMessage, CoachSession, LlmUsage
from tests.games.fakes import FlatAnalyser, make_game

pytestmark = pytest.mark.db

START = chess.Board().fen()
GOOD = "The engine likes [[move:a3|pos:1]] here: it keeps White at 50%."
BAD = "[[move:Nf3|pos:1]] wins: White is at 90%."
ANALYSE = tool_use_response(("t1", "analyze_position", {"fen": START, "multipv": 1}))


def answer(summary, *points, next_step="", lesson=""):
    return {"summary": summary, "points": list(points), "next_step": next_step, "lesson": lesson}


def point(text, board=None, line=None):
    return {"text": text, "board": board, "line": line}


def replies(*answers):
    stream = itertools.chain(answers, itertools.repeat(answers[-1]))
    return lambda request: next(stream)


class LineAnalyser(FlatAnalyser):
    """As FlatAnalyser, but each line goes on for ``plies`` moves, always the first legal move
    in UCI order."""

    def __init__(self, plies: int = 4) -> None:
        super().__init__()
        self.plies = plies

    async def analyse(self, board, *, depth, multipv=1, root_moves=None):
        infos = await super().analyse(board, depth=depth, multipv=multipv, root_moves=root_moves)
        for info in infos:
            after = board.copy()
            after.push(info["pv"][0])
            while len(info["pv"]) < self.plies and not after.is_game_over():
                move = min(after.legal_moves, key=lambda m: m.uci())
                info["pv"].append(move)
                after.push(move)
        return infos


def engine_line(plies: int) -> list[str]:
    """LineAnalyser's line from the start, in SAN."""
    board, line = chess.Board(), []
    for _ in range(plies):
        move = min(board.legal_moves, key=lambda m: m.uci())
        line.append(board.san(move))
        board.push(move)
    return line


@pytest.fixture
def game():
    return GameContext(start_fen=START, moves_san=[], user_color="white")


async def ask(services, game, question="What should I play?", **kwargs):
    turn = AskTurn(services, game, question, Level.from_sources(1500, None), **kwargs)
    return [e async for e in ask_flow(turn)]


def final(events):
    return next(e.data for e in events if e.name == "text")


async def test_tools_run_together_and_the_checked_answer_comes_as_a_card(
    services, fake_engine, game
):
    fake_engine(FlatAnalyser())
    services.llm = FakeLLM(
        replies(
            tool_use_response(
                ("t1", "analyze_position", {"fen": START, "multipv": 1}),
                ("t2", "evaluate_move", {"fen": START, "move": "Ke3"}),
            ),
            answer(
                GOOD,
                point(
                    "[[move:a3|pos:1]] keeps things quiet.",
                    board={"pos": 1, "arrows": [{"from": "a2", "to": "a3"}], "highlights": []},
                ),
                next_step="Play [[move:a3|pos:1]].",
            ),
        )
    )
    events = await ask(services, game)

    assert [e.name for e in events][-1] == "text"
    assert "ui_event" not in [e.name for e in events]
    reply = final(events)
    assert reply["check_status"] == "passed" and reply["positions"] == {"1": START}
    assert (
        reply["text"]
        == f"{GOOD}\n- [[move:a3|pos:1]] keeps things quiet.\nNext step: Play [[move:a3|pos:1]]."
    )
    assert reply["answer"] == {
        "summary": GOOD,
        "points": [
            {
                "text": "[[move:a3|pos:1]] keeps things quiet.",
                "board": {"fen": START, "arrows": [{"from": "a2", "to": "a3"}], "highlights": []},
                "line": None,
            }
        ],
        "next_step": "Play [[move:a3|pos:1]].",
        "lesson": "",
    }
    statuses = [e.data["text"] for e in events if e.name == "status"]
    assert statuses[0] == "Thinking" and "Analysing the position" in statuses

    second = services.llm.requests[1]
    results = second.messages[-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]
    assert results[1]["is_error"] and "illegal_move" in results[1]["content"]
    assert "is_error" not in results[0]
    assert second.messages[-2]["role"] == "assistant"
    assert second.output_schema == ANSWER_SCHEMA
    tools = [t["name"] for t in second.tools]
    assert "analyze_position" in tools
    assert "show_on_board" not in tools and "find_puzzles" not in tools
    assert "<question>\nWhat should I play?" in services.llm.requests[0].messages[0]["content"]


async def test_a_failing_answer_is_repaired_once_then_replaced(services, fake_engine, game):
    fake_engine(FlatAnalyser())
    services.llm = FakeLLM(replies(ANALYSE, answer(BAD), answer(GOOD)))
    events = await ask(services, game)
    assert final(events)["check_status"] == "repaired"
    repair = services.llm.requests[2].messages[-1]["content"]
    assert "- summary:" in repair and "90%" in repair and "whole JSON" in repair

    services.llm = FakeLLM(replies(ANALYSE, answer(BAD)))
    events = await ask(services, game)
    assert final(events) == {
        "text": FALLBACK,
        "check_status": "template",
        "positions": {"1": START},
        "answer": None,
    }


async def test_an_answer_that_isnt_json_is_repaired(services, fake_engine, game):
    fake_engine(FlatAnalyser())
    services.llm = FakeLLM(replies(ANALYSE, "Play a3.", answer(GOOD)))
    events = await ask(services, game)
    assert final(events)["check_status"] == "repaired"
    assert "JSON object" in services.llm.requests[2].messages[-1]["content"]


async def test_what_still_fails_after_the_repair_is_dropped(services, fake_engine, game):
    fake_engine(FlatAnalyser())
    draft = answer(
        GOOD,
        point(
            "[[move:a3|pos:1]] keeps the balance.", board={"pos": 7, "arrows": [], "highlights": []}
        ),
        point("[[move:a4|pos:1]] is the only move."),
        point("Your king is safe."),
        next_step="Aim for 90% with [[move:a3|pos:1]].",
        lesson="Keep your king safe.",
    )
    services.llm = FakeLLM(replies(ANALYSE, draft))
    events = await ask(services, game)

    reply = final(events)
    assert reply["check_status"] == "partial"
    assert reply["answer"]["points"] == [
        {"text": "[[move:a3|pos:1]] keeps the balance.", "board": None, "line": None},
        {"text": "Your king is safe.", "board": None, "line": None},
    ]
    assert (reply["answer"]["next_step"], reply["answer"]["lesson"]) == ("", "Keep your king safe.")
    repair = services.llm.requests[2].messages[-1]["content"]
    assert "- point 1 board: board: no position 7" in repair
    assert "- point 2:" in repair and "- next_step:" in repair


async def test_an_engine_line_is_checked_then_laid_out_as_steps(services, fake_engine, game):
    fake_engine(LineAnalyser(plies=4))
    line = engine_line(4)  # a3 a5 Ra2 Ra6
    invented = {"pos": 1, "moves": ["e4", "e5"], "notes": ["", ""]}
    copied = {
        "pos": 1,
        "moves": line[:3],
        "notes": ["Makes room for the rook.", "Mirrors it, at 90%.", "Lifts the rook."],
    }
    services.llm = FakeLLM(
        replies(
            ANALYSE,
            answer(GOOD, point("Here is the engine's line.", line=invented)),
            answer(GOOD, point("Here is the engine's line.", line=copied)),
        )
    )
    events = await ask(services, game)

    repair = services.llm.requests[2].messages[-1]["content"]
    assert "- point 1 line: line e4 e5 from position 1 doesn't follow an engine line" in repair
    reply = final(events)
    assert reply["check_status"] == "partial"  # the second note's 90% is dropped
    walk = reply["answer"]["points"][0]["line"]
    assert walk["start_fen"] == START
    board, expected = chess.Board(), []
    for san, by, note in zip(
        line[:3],
        ["user", "coach", "user"],
        ["Makes room for the rook.", "", "Lifts the rook."],
        strict=True,
    ):
        move = board.parse_san(san)
        board.push(move)
        expected.append({"san": san, "uci": move.uci(), "by": by, "fen": board.fen(), "note": note})
    assert walk["steps"] == expected


async def test_a_line_is_trimmed_and_spelled_as_the_engine_writes_it(services, fake_engine, game):
    fake_engine(LineAnalyser(plies=8))
    line = engine_line(8)
    services.llm = FakeLLM(
        replies(
            ANALYSE,
            answer(
                GOOD,
                point("The engine's line.", line={"pos": 1, "moves": [*line, "h3"], "notes": []}),
            ),
        )
    )
    reply = final(await ask(services, game))
    steps = reply["answer"]["points"][0]["line"]["steps"]
    assert reply["check_status"] == "passed"
    assert [s["san"] for s in steps] == line[: loop.MAX_LINE_MOVES]
    assert {s["note"] for s in steps} == {""}


async def test_the_fake_coach_answers_with_the_engines_line(services, fake_engine, game):
    fake_engine(LineAnalyser(plies=6))
    events = await ask(services, game)  # services.llm is the default FakeLLM
    reply = final(events)
    assert reply["check_status"] == "passed"
    (only,) = reply["answer"]["points"]
    assert only["board"]["arrows"] == [{"from": "a2", "to": "a3"}]
    assert [s["san"] for s in only["line"]["steps"]] == engine_line(4)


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

    services.llm = FakeLLM(replies(ANALYSE, answer(GOOD, point("Try [[move:a3|pos:1]]."))))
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
        f"{GOOD}\n- Try [[move:a3|pos:1]].",
        "passed",
        PROMPT_VERSION,
    )
    assert rows[1].data["answer"]["points"] == [
        {"text": "Try [[move:a3|pos:1]].", "board": None, "line": None}
    ]
    assert rows[1].ui_events is None
    assert usage == 2
    json.dumps(rows[0].tool_result)  # stored as plain JSON


# Questions about an earlier move

OPENING = ["e4", "e5", "Nf3", "Nc6"]


def fen_after(plies):
    board = chess.Board()
    for san in OPENING[:plies]:
        board.push_san(san)
    return board.fen()


def looking_at(ply):
    return GameContext(start_fen=START, moves_san=OPENING, user_color="white", ply=ply)


def test_without_a_selected_move_the_coach_is_told_the_current_position():
    game = looking_at(None)
    assert game.fens == [fen_after(4)] and game.label is None
    assert game.describe() == (
        "The player has white; you, the coach, play the other side.\n"
        "Moves so far: 1. e4 e5 2. Nf3 Nc6\n"
        f"Current position (pos 1): {fen_after(4)}, white to move."
    )


@pytest.mark.parametrize(
    ("ply", "label", "who", "before", "after"),
    [
        (3, "2. Nf3", "the player", "1. e4 e5", "2... Nc6"),
        (2, "1... e5", "the other side", "1. e4", "2. Nf3 Nc6"),
        (1, "1. e4", "the player", "(none)", "1... e5 2. Nf3 Nc6"),
    ],
)
def test_a_selected_move_comes_with_the_positions_around_it(ply, label, who, before, after):
    game = looking_at(ply)
    assert game.label == label
    assert game.fens == [fen_after(ply - 1), fen_after(ply), fen_after(4)]
    text = game.describe()
    assert f"{label}, played by {who}," in text
    assert f"Moves before it: {before}\n" in text
    assert f"Moves played afterwards: {after}\n" in text
    assert f"Position before it (pos 1): {fen_after(ply - 1)}" in text
    assert f"(pos 2): {fen_after(ply)}" in text
    assert f"Latest position in the game (pos 3): {fen_after(4)}" in text


def test_the_last_move_and_the_start_share_position_ids():
    last = looking_at(4)
    assert last.fens == [fen_after(3), fen_after(4)]
    assert f"Latest position in the game (pos 2): {fen_after(4)}" in last.describe()
    start = looking_at(0)
    assert start.fens == [START, fen_after(4)] and start.label == "the starting position"
    assert f"Selected position (pos 1): {START}" in start.describe()


async def test_alternatives_to_an_earlier_move_pass_the_checker(services, fake_engine):
    fake_engine(FlatAnalyser())
    fen = fen_after(2)
    analyse = tool_use_response(("t1", "analyze_position", {"fen": fen, "multipv": 1}))
    services.llm = FakeLLM(replies(analyse, answer("[[move:a3|pos:1]] was the best move.")))
    reply = final(await ask(services, looking_at(3), "What was better?"))
    assert reply["check_status"] == "passed"
    assert reply["positions"]["1"] == fen
