"""Resigning, a finished game's review, second tries at a mistake, and Claude's summary."""

import asyncio

import chess
import pytest
from chess.engine import Cp
from sqlalchemy import select

from app.coach.llm import FakeLLM, LLMResponse
from app.coach.quota import MemoryTurnQuota
from app.models import CoachSession, Explanation, Game
from tests.api.test_sessions import post, start
from tests.games.fakes import FlatAnalyser, make_game
from tests.tools.deep.scripted import ScriptedAnalyser

pytestmark = pytest.mark.db

# White's knight can fork king and queen, and plays Kd1 instead.
FORK = "8/4k3/1q6/8/8/2N5/4P3/4K3 w - - 0 1"
MOVE = {"type": "move", "uci": "e1d1"}
RESIGN = {"board_event": {"type": "resign"}}
GOOD = {
    "overview": "You lost your way with [[move:Kd1|pos:1]], which left you at 7.1%.",
    "went_well": "You reached a position where a knight could win a queen.",
    "work_on": "Look for checks first: [[move:Nd5+|pos:1]] was the best move.",
    "lesson": "Before a quiet move, list your checks.",
}


def after(uci: str) -> str:
    board = chess.Board(FORK)
    board.push_uci(uci)
    return board.fen()


@pytest.fixture
def forked(fake_engine):
    """An engine that knows the fork; other positions are even."""
    return fake_engine(
        ScriptedAnalyser(
            {
                FORK: [
                    (Cp(900), ["c3d5", "e7d6", "d5b6"]),
                    (Cp(850), ["e2e4"]),
                    (Cp(-700), ["e1d1"]),
                    (Cp(-700), ["e1f1"]),
                ],
                after("e1d1"): [(Cp(700), ["b6b3", "d1d2"]), (Cp(650), ["b6b2"])],
                after("e1f1"): [(Cp(700), ["b6b2"]), (Cp(650), ["b6b3"])],
                after("e2e4"): [(Cp(-850), ["b6b3"]), (Cp(-900), ["b6b2"])],
            },
            fallback=True,
        )
    )


@pytest.fixture
async def lost(client, services, forked):
    """A game the player resigned after missing the fork: its session's URL."""
    session_id = (await start(client, start_fen=FORK, opponent_rating=1000))["id"]
    await post(client, session_id, {"board_event": MOVE})
    await services.tasks.drain()
    await post(client, session_id, RESIGN)
    return f"/coach/sessions/{session_id}"


def scripted(*answers):
    replies = list(answers)
    return FakeLLM(lambda request: replies.pop(0) if len(replies) > 1 else replies[0])


# Resigning


async def test_resigning_ends_the_game_until_a_move_is_taken_back(client, services, fake_engine):
    fake_engine(FlatAnalyser())
    session_id = (await start(client))["id"]
    events = await post(client, session_id, RESIGN)
    assert [(n, e["code"]) for n, e in events] == [("error", "cannot_resign")]

    move = {"type": "move", "uci": "e2e4"}
    await post(client, session_id, {"board_event": move})
    events = await post(client, session_id, RESIGN)
    assert [n for n, _ in events] == ["game_over"]
    game = (await client.get(f"/coach/sessions/{session_id}")).json()["game"]
    assert (game["result"], game["termination"], game["to_move"]) == ("0-1", "resignation", None)

    # Neither side plays on, and it can't be resigned twice.
    for event in (RESIGN["board_event"], {"type": "move", "uci": "d2d4"}, {"type": "coach_move"}):
        events = await post(client, session_id, {"board_event": event})
        assert [(n, e["code"]) for n, e in events] == [("error", "game_over")]

    events = await post(client, session_id, {"board_event": move | {"uci": "d2d4", "ply": 1}})
    assert [n for n, _ in events] == ["move_played", "move_played"]
    game = (await client.get(f"/coach/sessions/{session_id}")).json()["game"]
    assert (game["result"], game["termination"], game["to_move"]) == (None, None, "user")
    await services.tasks.drain()


async def test_black_resigns_and_an_imported_game_cant_be(client, services, fake_engine):
    fake_engine(FlatAnalyser())
    black = (await start(client, user_color="black"))["id"]
    await post(client, black, {"board_event": {"type": "coach_move"}})
    reply = {"type": "move", "uci": "e7e5"}
    await post(client, black, {"board_event": reply})
    [(_, over)] = await post(client, black, RESIGN)
    assert over["result"] == "1-0"

    imported = (await start(client, pgn="1. e4 e5 2. Nf3 *"))["id"]
    events = await post(client, imported, RESIGN)
    assert [(n, e["code"]) for n, e in events] == [("error", "cannot_resign")]
    await services.tasks.drain()


# The review


async def test_a_finished_game_is_reviewed(client, lost):
    review = (await client.get(f"{lost}/review")).json()
    assert (review["result"], review["termination"]) == ("0-1", "resignation")
    assert review["unrated"] == 0 and review["summary"] is None
    [moment] = review["moments"]
    assert (moment["label"], moment["classification"]) == ("1. Kd1", "blunder")
    assert (moment["fen"], moment["best"]) == (FORK, {"san": "Nd5+", "uci": "c3d5"})
    assert moment["tactic"] == "missed"
    assert moment["note"] == "[[move:Nd5+|pos:1]] wins a queen."
    assert [s["san"] for s in moment["better_line"]["steps"]] == ["Nd5+", "Kd6", "Nxb6"]
    assert review["user"]["grades"]["tactics"]["missed"] == 1
    assert review["user"]["elo"]["low"] is None  # one move says nothing


async def test_no_review_before_the_end_or_of_someone_elses_game(client, services, fake_engine):
    fake_engine(FlatAnalyser())
    session_id = (await start(client))["id"]
    response = await client.get(f"/coach/sessions/{session_id}/review")
    assert response.status_code == 409 and response.json()["detail"]["code"] == "not_finished"

    async with services.sessionmaker() as session:
        game_id = await make_game(session, moves=["f3", "e5", "g4", "Qh4#"])
        game = await session.get(Game, game_id)
        game.result = "0-1"
        theirs = CoachSession(user_id=game.user_id, mode="sparring", game_id=game_id, state={})
        session.add(theirs)
        await session.commit()
        url = f"/coach/sessions/{theirs.id}/review"
    assert (await client.get(url)).status_code == 404
    assert (await client.post(f"{url}/summary")).status_code == 404
    retry = {"ply": 1, "uci": "e2e4"}
    assert (await client.post(f"{url}/retry", json=retry)).status_code == 404


async def test_a_second_try_at_a_mistake(client, lost):
    before = (await client.get(lost)).json()

    async def retry(uci, ply=1):
        return await client.post(f"{lost}/review/retry", json={"ply": ply, "uci": uci})

    best = (await retry("c3d5")).json()
    assert best["correct"] and best["guess"]["classification"] == "best"
    assert (await retry("e2e4")).json()["correct"]  # nearly as good
    for uci in ("e1d1", "e1f1"):  # the move played, and another bad one
        wrong = (await retry(uci)).json()
        assert not wrong["correct"] and "Nd5" not in wrong["text"]

    illegal = await retry("c3c4")
    assert illegal.status_code == 422 and illegal.json()["detail"]["code"] == "illegal_move"
    not_a_mistake = await retry("e2e4", ply=2)
    assert not_a_mistake.status_code == 422
    assert not_a_mistake.json()["detail"]["code"] == "bad_ply"
    assert (await client.get(lost)).json() == before


# The summary


async def test_the_summary_is_written_once_and_kept(client, services, lost):
    services.llm = scripted(GOOD)
    written = (await client.post(f"{lost}/review/summary")).json()
    assert written["reason"] is None
    summary = written["summary"]
    assert {k: summary[k] for k in GOOD} == GOOD and summary["check_status"] == "passed"
    assert summary["positions"]["1"] == FORK
    [request] = services.llm.requests
    assert '"player_result": "lost"' in request.messages[0]["content"]

    assert (await client.post(f"{lost}/review/summary")).json() == written
    assert (await client.get(f"{lost}/review")).json()["summary"] == summary
    assert len(services.llm.requests) == 1


async def test_a_failing_part_is_rewritten_then_dropped(client, services, lost):
    bad = GOOD | {"work_on": "You were at 63% before [[move:Kd1|pos:1]]."}
    services.llm = scripted(bad, bad | {"overview": "Not asked for."})
    summary = (await client.post(f"{lost}/review/summary")).json()["summary"]
    assert summary["work_on"] == "" and summary["check_status"] == "partial"
    assert summary["overview"] == GOOD["overview"]  # it had passed, so it stays
    assert "63%" in services.llm.requests[1].messages[-1]["content"]


async def test_a_repaired_summary_is_kept(client, services, lost):
    services.llm = scripted(GOOD | {"lesson": "Play [[move:Nd6|pos:1]]."}, GOOD)
    summary = (await client.post(f"{lost}/review/summary")).json()["summary"]
    assert summary["check_status"] == "repaired" and summary["lesson"] == GOOD["lesson"]


async def test_how_it_ended_and_the_openings_name_can_be_said(client, services, fake_engine):
    fake_engine(FlatAnalyser())
    pin = "1. e4 c5 2. Nf3 e6 3. d4 cxd4 4. Nxd4 Nf6 5. Nc3 Bb4"  # Sicilian: Pin Variation
    mate = " 6. e5 Nc6 7. exf6 Qc7 8. fxg7 Ne7 9. gxh8=Q+ Ng8 10. Nb5 f5 11. Qxg8+ Bf8"
    mate += " 12. Qh5+ Ke7 13. Bg5#"
    session_id = (await start(client, pgn=pin + mate))["id"]
    await services.tasks.drain()
    url = f"/coach/sessions/{session_id}/review"
    assert "Pin Variation" in (await client.get(url)).json()["opening"]["name"]
    said = {"overview": "Your Pin Variation ended in checkmate.", "lesson": "Use the pin."}
    services.llm = scripted(GOOD | said | {"went_well": "", "work_on": ""})
    summary = (await client.post(f"{url}/summary")).json()["summary"]
    assert summary["overview"] == said["overview"]
    assert summary["lesson"] == ""  # a tactic no tool reported


async def test_two_requests_at_once_share_one_call(client, services, lost):
    services.llm = scripted(GOOD)
    url = f"{lost}/review/summary"
    first, second = await asyncio.gather(client.post(url), client.post(url))
    assert first.json() == second.json() and first.json()["summary"]
    assert len(services.llm.requests) == 1 and services.summaries == {}


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (LLMResponse(content=[], stop_reason="refusal", model="fake"), "refusal"),
        ("not json", "bad_output"),
    ],
)
async def test_without_a_summary_the_review_still_works(client, services, lost, reply, reason):
    services.llm = scripted(reply)
    response = (await client.post(f"{lost}/review/summary")).json()
    assert response == {"summary": None, "reason": reason}
    assert (await client.get(f"{lost}/review")).json()["summary"] is None
    async with services.sessionmaker() as session:
        assert not (await session.scalars(select(Explanation))).all()


async def test_the_summary_counts_towards_the_daily_limit(client, services, lost):
    services.quota = MemoryTurnQuota(limit=1)
    services.llm = scripted("not json")
    url = f"{lost}/review/summary"
    assert (await client.post(url)).json()["reason"] == "bad_output"
    assert (await client.post(url)).json() == {"summary": None, "reason": "daily_limit"}
    assert len(services.llm.requests) == 1
