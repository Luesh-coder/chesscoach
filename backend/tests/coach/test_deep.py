"""Clicking "Deep analysis": the walkthrough, the narration, its checks and its cache."""

import itertools

import pytest
from sqlalchemy import func, select

from app.coach import claims
from app.coach.deep import deep_analysis_flow
from app.coach.levels import Level
from app.coach.llm import FakeLLM, LLMResponse
from app.coach.quiz import quiz_result
from app.coach.quota import MemoryTurnQuota
from app.games.play import PlayError, prepare_deep_analysis
from app.models import LlmUsage
from tests.games.fakes import make_game
from tests.tools.deep.scripted import KBGVT, KBGVT_LINE, ScriptedAnalyser, script_line

pytestmark = pytest.mark.db

BEGINNER, INTERMEDIATE, ADVANCED = (Level.from_sources(r, None) for r in (800, 1400, 2000))

GOOD = {
    "headline": "[[move:Qxe7+|pos:1]] gives up the queen and keeps you at 75.1%, where the best "
    "other move scores 32.4%.",
    "steps": [
        {"ply": 1, "text": "You give up the queen with [[move:Qxe7+|pos:1]]."},
        {"ply": 2, "text": "[[move:Kxe7|pos:2]] takes the sacrifice."},
        {"ply": 5, "text": "[[move:Nxb6|pos:5]] wins the queen back."},
    ],
    "takeaway": "When the king comes forward, look for checks that win material back.",
}
BAD_STEP = {"ply": 5, "text": "[[move:Nxb6|pos:5]] wins the queen back: you're at 99%."}


@pytest.fixture
async def game(services, fake_engine, tool_cache):
    fake_engine(ScriptedAnalyser(script_line(KBGVT, KBGVT_LINE, 300, alternative_cp=-200)))
    async with services.sessionmaker() as session:
        return await make_game(session, start_fen=KBGVT, moves=["Qxe7+"])


def replies(*answers):
    """A FakeLLM responder giving ``answers`` in turn (the last one repeats)."""
    stream = itertools.chain(answers, itertools.repeat(answers[-1]))
    return lambda request: next(stream)


async def click(services, game, level=BEGINNER, ply=1):
    events = [
        e async for e in deep_analysis_flow(services, game_id=game, game_ply=ply, level=level)
    ]
    return {e.name: e.data for e in events}, [e.name for e in events]


async def test_the_walkthrough_comes_first_and_the_template_without_claude(services, game):
    data, names = await click(services, game)
    assert names == ["status", "walkthrough", "status", "narration"]
    walk = data["walkthrough"]
    assert walk["move"] == "Qxe7+" and walk["mover_role"] == "user" and walk["band"] == "beginner"
    assert [s["ply"] for s in walk["steps"]] == [1, 2, 5]
    assert walk["quiz_plies"] == [3, 5, 7]
    assert walk["positions"]["1"] == KBGVT
    # The default fake LLM writes nothing, so the templates stay.
    narration = data["narration"]
    assert (narration["check_status"], narration["source"]) == ("template", "template")
    assert [s["text"] for s in narration["steps"]] == [s["template"] for s in walk["steps"]]


@pytest.mark.parametrize(
    ("level", "plies"),
    [(BEGINNER, [1, 2, 5]), (INTERMEDIATE, [1, 2, 3, 5]), (ADVANCED, [1, 2, 3, 5, 7])],
)
async def test_templates_are_chosen_by_level_and_pass_the_checker(services, game, level, plies):
    data, _ = await click(services, game, level)
    walk = data["walkthrough"]
    assert [s["ply"] for s in walk["steps"]] == plies
    facts = claims.Facts.from_outputs({int(p): f for p, f in walk["positions"].items()}, [walk])
    for text in [walk["headline"], *(s["template"] for s in walk["steps"])]:
        assert "[[move:" in text
        assert claims.check(text, facts) == [], text


async def test_a_checked_narration_is_cached_for_everyone(services, game):
    services.llm = FakeLLM(replies(GOOD))
    data, _ = await click(services, game)
    assert (data["narration"]["check_status"], data["narration"]["source"]) == ("passed", "model")
    assert data["narration"]["steps"][2]["text"] == GOOD["steps"][2]["text"]
    request = services.llm.requests[0]
    assert request.route == "narration" and request.output_schema is not None
    assert "beginner" in request.system and "Kxe7" in request.messages[0]["content"]

    again, _ = await click(services, game)
    assert again["narration"]["source"] == "cache"
    assert len(services.llm.requests) == 1
    async with services.sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(LlmUsage)) == 1

    other_level, _ = await click(services, game, ADVANCED)
    assert other_level["narration"]["source"] == "model"  # another band, another narration


async def test_a_failing_narration_gets_one_repair(services, game):
    bad = {**GOOD, "steps": [*GOOD["steps"][:2], BAD_STEP]}
    services.llm = FakeLLM(replies(bad, GOOD))
    data, _ = await click(services, game)
    assert data["narration"]["check_status"] == "repaired"
    repair = services.llm.requests[1].messages
    assert [m["role"] for m in repair] == ["user", "assistant", "user"]
    assert "99%" in repair[2]["content"] and "step:5" in repair[2]["content"]


async def test_what_still_fails_keeps_its_template(services, game):
    bad = {**GOOD, "steps": [*GOOD["steps"][:2], BAD_STEP]}
    services.llm = FakeLLM(replies(bad))
    data, _ = await click(services, game)
    narration, walk = data["narration"], data["walkthrough"]
    assert narration["check_status"] == "partial"
    assert narration["steps"][0]["text"] == GOOD["steps"][0]["text"]
    assert narration["steps"][2]["text"] == walk["steps"][2]["template"]
    await click(services, game)
    assert len(services.llm.requests) == 4  # two tries each time: a partial one isn't cached


async def test_refusals_errors_and_the_daily_limit_fall_back_to_templates(services, game):
    refusal = LLMResponse(content=[], stop_reason="refusal", model="fake")
    services.llm = FakeLLM(replies(refusal))
    data, _ = await click(services, game)
    assert data["narration"]["source"] == "template"

    services.llm = FakeLLM(replies("not json"))
    data, _ = await click(services, game)
    assert data["narration"]["source"] == "template"

    services.quota = MemoryTurnQuota(limit=0)
    services.llm = FakeLLM(replies(GOOD))
    data, _ = await click(services, game)
    assert data["narration"]["source"] == "template" and services.llm.requests == []


async def test_a_move_that_isnt_good_has_no_deep_analysis(services, game):
    with pytest.raises(PlayError):
        await click(services, game, ply=2)


async def test_the_quiz(services, game):
    right = await quiz_result(
        services, game_id=game, game_ply=1, line_ply=3, guess="c3d5", level=BEGINNER
    )
    assert right.data["correct"] is True and right.data["answer"]["san"] == "Nd5+"

    wrong = await quiz_result(
        services, game_id=game, game_ply=1, line_ply=3, guess="Nb5", level=BEGINNER
    )
    assert wrong.data["correct"] is False
    assert wrong.data["guess"]["san"] == "Nb5"
    assert wrong.data["guess"]["mover_win_pct"] < wrong.data["answer"]["mover_win_pct"]
    assert "[[move:Nd5+|pos:3]]" in wrong.data["text"]

    with pytest.raises(PlayError, match="quiz"):
        await quiz_result(
            services, game_id=game, game_ply=1, line_ply=2, guess="Kxe7", level=BEGINNER
        )


async def test_a_click_during_the_warm_up_waits_for_it(services, fake_engine, tool_cache):
    analyser = fake_engine(
        ScriptedAnalyser(script_line(KBGVT, KBGVT_LINE, 300, alternative_cp=-200), delay=0.01)
    )
    async with services.sessionmaker() as session:
        game_id = await make_game(session, start_fen=KBGVT, moves=["Qxe7+"])
    row_fen = KBGVT
    prepare_deep_analysis(services, row_fen, "e2e7")
    assert (row_fen, "e2e7") in services.warmups
    data, _ = await click(services, game_id)
    assert data["walkthrough"]["move"] == "Qxe7+"
    assert services.warmups == {}
    together = len(analyser.calls)

    # The same analysis alone, for comparison: the click above added no searches of its own.
    tool_cache._entries.clear()
    analyser.calls.clear()
    prepare_deep_analysis(services, row_fen, "e2e7")
    await services.tasks.drain()
    assert together == len(analyser.calls) > 0
