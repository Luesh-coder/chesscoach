"""The coach API end to end, with a fake engine and the fake LLM."""

import contextlib
import json
import uuid
from datetime import timedelta

import chess
import httpx
import pytest
from sqlalchemy import func, select, update

from app.main import create_app
from app.models import CoachSession, Game, GameMove, User
from tests.games.fakes import FlatAnalyser, make_game
from tests.tools.deep.scripted import KBGVT, KBGVT_LINE, ScriptedAnalyser, script_line

pytestmark = pytest.mark.db


@pytest.fixture
async def client(services):
    @contextlib.asynccontextmanager
    async def test_services(settings):
        yield services

    app = create_app(services.settings, services_factory=test_services)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


def parse_sse(text):
    events = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        name, data = None, []
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].strip())
        if name:
            events.append((name, json.loads("\n".join(data))))
    return events


async def post(client, session_id, body):
    response = await client.post(f"/coach/sessions/{session_id}/messages", json=body)
    assert response.status_code == 200, response.text
    events = parse_sse(response.text)
    assert events[-1] == ("done", {})
    return events[:-1]


async def start(client, **body):
    response = await client.post("/coach/sessions", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def test_play_a_move_and_get_the_coachs_reply(client, services, fake_engine):
    fake_engine(FlatAnalyser())
    assert (await client.get("/healthz")).json() == {"ok": True}
    state = await start(client)
    assert state["game"]["to_move"] == "user" and state["level"]["band"] == "intermediate"
    assert state["game"]["opponent_rating"] == 1200

    events = await post(client, state["id"], {"board_event": {"type": "move", "uci": "e2e4"}})
    assert [name for name, _ in events] == ["move_played", "move_played"]

    # Both moves are rated in the background.
    await services.tasks.drain()
    state = (await client.get(f"/coach/sessions/{state['id']}")).json()
    assert [(m["ply"], m["by"]) for m in state["game"]["moves"]] == [(1, "user"), (2, "coach")]
    assert all(m["rating"]["classification"] for m in state["game"]["moves"])
    assert state["game"]["to_move"] == "user"


async def test_the_coach_opens_when_the_player_has_black(client, fake_engine):
    fake_engine(FlatAnalyser())
    state = await start(client, user_color="black", opponent_rating=2000)
    assert state["game"]["to_move"] == "coach" and state["game"]["opponent_rating"] == 2000
    events = await post(client, state["id"], {"board_event": {"type": "coach_move"}})
    assert events[0][0] == "move_played" and events[0][1]["by"] == "coach"


async def test_errors_come_as_events_or_422s(client, fake_engine):
    fake_engine(FlatAnalyser())
    state = await start(client)
    events = await post(client, state["id"], {"board_event": {"type": "move", "uci": "e2e5"}})
    assert events[0][0] == "error" and events[0][1]["code"] == "illegal_move"

    both = {"text": "hi", "board_event": {"type": "coach_move"}}
    response = await client.post(f"/coach/sessions/{state['id']}/messages", json=both)
    assert response.status_code == 422
    response = await client.post("/coach/sessions", json={"pgn": "1. e4 e5 2. Ke3"})
    assert response.status_code == 422 and response.json()["detail"]["ply"] == 3
    response = await client.get(f"/coach/sessions/{uuid.uuid4()}")
    assert response.status_code == 404


async def test_someone_elses_session_is_not_found(client, services, fake_engine):
    async with services.sessionmaker() as session:
        other = User(display_name="Someone else")
        session.add(other)
        await session.flush()
        game = Game(
            user_id=other.id,
            source="play",
            start_fen=chess.STARTING_FEN,
            user_color="white",
            opponent_rating=1200,
        )
        session.add(game)
        await session.flush()
        theirs = CoachSession(user_id=other.id, mode="sparring", game_id=game.id, state={})
        session.add(theirs)
        await session.commit()
    assert (await client.get(f"/coach/sessions/{theirs.id}")).status_code == 404


async def test_an_imported_game_is_rated_in_the_background(client, services, fake_engine):
    fake_engine(FlatAnalyser())
    pgn = '[White "Me"]\n[WhiteElo "850"]\n\n1. e4 {a comment} e5 2. Nf3 Nc6 *'
    state = await start(client, pgn=pgn)
    assert state["level"] == {"rating": 850, "band": "beginner"}
    assert [m["by"] for m in state["game"]["moves"]] == ["user", "opponent"] * 2
    assert state["game"]["headers"] == {"White": "Me", "WhiteElo": "850"}
    await services.tasks.drain()
    state = (await client.get(f"/coach/sessions/{state['id']}")).json()
    assert all(m["rating"] for m in state["game"]["moves"])

    # Play on from move 2: the coach takes over Black.
    events = await post(
        client, state["id"], {"board_event": {"type": "move", "uci": "d2d4", "ply": 3}}
    )
    assert [d["by"] for name, d in events if name == "move_played"] == ["user", "coach"]


async def test_deep_analysis_and_a_question(client, services, fake_engine, tool_cache):
    fake_engine(
        ScriptedAnalyser(script_line(KBGVT, KBGVT_LINE, 300, alternative_cp=-200), fallback=True)
    )
    state = await start(client, start_fen=KBGVT, rating=2000)
    session_id = state["id"]
    await post(client, session_id, {"board_event": {"type": "move", "uci": "e2e7"}})
    await services.tasks.drain()
    state = (await client.get(f"/coach/sessions/{session_id}")).json()
    assert state["game"]["moves"][0]["rating"]["brilliant"]

    events = await post(client, session_id, {"board_event": {"type": "deep_analysis", "ply": 1}})
    names = [name for name, _ in events]
    assert names == ["status", "walkthrough", "status", "narration"]
    walk = dict(events)["walkthrough"]
    assert walk["band"] == "advanced" and walk["mover_role"] == "user"

    events = await post(
        client,
        session_id,
        {"board_event": {"type": "quiz_guess", "ply": 1, "line_ply": 3, "uci": "c3d5"}},
    )
    assert events == [("quiz_result", events[0][1])] and events[0][1]["correct"]

    events = await post(client, session_id, {"text": "Why did that work?"})
    assert events[-1][0] == "text"
    answer = events[-1][1]["answer"]  # the fake coach's card: the engine's first line
    assert answer["summary"] and answer["points"][0]["line"]["steps"]

    state = (await client.get(f"/coach/sessions/{session_id}")).json()
    kinds = [(m["role"], m["kind"]) for m in state["messages"]]
    assert kinds == [
        ("user", "board_event"),
        ("assistant", "narration"),
        ("user", "board_event"),
        ("user", "text"),
        ("assistant", "text"),
    ]
    assert state["messages"][-1]["data"]["answer"] == answer


async def test_me_and_my_rating(client, fake_engine):
    fake_engine(FlatAnalyser())
    me = (await client.get("/me")).json()
    assert me["profile"] == {"rating": None, "rating_source": None}
    me = (await client.patch("/me/profile", json={"rating": 2100})).json()
    assert me["profile"] == {"rating": 2100, "rating_source": "self"}
    state = await start(client)
    assert state["level"]["band"] == "advanced" and state["game"]["opponent_rating"] == 2100


async def test_a_question_about_an_earlier_move(client, services, fake_engine):
    fake_engine(FlatAnalyser())
    state = await start(client, pgn="1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 *")
    await services.tasks.drain()
    url, moves = f"/coach/sessions/{state['id']}", state["game"]["moves"]

    events = await post(client, state["id"], {"text": "What was better?", "ply": 3})
    name, reply = events[-1]
    assert name == "text"
    # The fake coach analyses pos 1: the position the move was played from.
    assert reply["answer"]["points"][0]["board"]["fen"] == moves[2]["fen_before"]
    assert reply["positions"]["2"] == moves[2]["fen_after"]
    messages = (await client.get(url)).json()["messages"]
    assert messages[0]["data"] == {"ply": 3, "label": "2. Nf3"}

    # A later question sees which move the first was about.
    await post(client, state["id"], {"text": "And now?"})
    asked = [r for r in services.llm.requests if "And now?" in str(r.messages[-1]["content"])]
    assert asked[0].messages[0]["content"] == "(About 2. Nf3) What was better?"
    assert "Current position (pos 1)" in asked[0].messages[-1]["content"]

    before = (await client.get(url)).json()["messages"]
    events = await post(client, state["id"], {"text": "And here?", "ply": 7})
    assert [(n, e["code"]) for n, e in events] == [("error", "bad_ply")]
    assert (await client.get(url)).json()["messages"] == before

    for body in (
        {"text": "hi", "ply": -1},
        {"board_event": {"type": "coach_move"}, "ply": 1},
    ):
        assert (await client.post(f"{url}/messages", json=body)).status_code == 422


async def listed(client, **params):
    response = await client.get("/coach/sessions", params=params)
    assert response.status_code == 200, response.text
    return response.json()["sessions"]


async def test_unfinished_games_are_listed_the_last_played_first(client, services, fake_engine):
    fake_engine(FlatAnalyser())
    assert await listed(client, unfinished=True) == []
    await start(client)  # never played: not listed
    first = await start(client, opponent_rating=900)
    second = await start(client, user_color="black", pgn="1. e4 e5 2. Nf3 *")
    async with services.sessionmaker() as session:  # someone else's game: not listed
        game_id = await make_game(session, moves=["e4", "e5"])
        game = await session.get(Game, game_id)
        session.add(CoachSession(user_id=game.user_id, mode="sparring", game_id=game_id, state={}))
        await session.commit()
    await post(client, first["id"], {"board_event": {"type": "move", "uci": "e2e4"}})

    games = await listed(client, unfinished=True)
    assert [g["id"] for g in games] == [first["id"], second["id"]]
    state = (await client.get(f"/coach/sessions/{first['id']}")).json()["game"]
    last = state["moves"][-1]
    assert {k: v for k, v in games[0].items() if k != "played_at"} == {
        "id": first["id"],
        "source": "play",
        "user_color": "white",
        "opponent_rating": 900,
        "result": None,
        "plies": 2,
        "last_move": last["san"],
        "fen": last["fen_after"],
        "to_move": "user",
    }
    assert games[0]["played_at"] > games[1]["played_at"]
    assert (games[1]["source"], games[1]["plies"], games[1]["to_move"]) == ("pgn", 3, "user")

    # Playing the other one brings it to the top.
    await post(client, second["id"], {"board_event": {"type": "move", "uci": "b8c6"}})
    games = await listed(client, unfinished=True)
    assert [g["id"] for g in games] == [second["id"], first["id"]]
    await services.tasks.drain()


async def test_a_finished_game_leaves_the_list_until_it_is_taken_back(
    client, services, fake_engine
):
    fake_engine(FlatAnalyser())
    session_id = (await start(client, start_fen="6k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1"))["id"]
    events = await post(client, session_id, {"board_event": {"type": "move", "uci": "a1a8"}})
    assert "game_over" in [name for name, _ in events]
    assert await listed(client, unfinished=True) == []
    [finished] = await listed(client)
    assert (finished["result"], finished["to_move"]) == ("1-0", None)

    await post(client, session_id, {"board_event": {"type": "move", "uci": "e1e2", "ply": 1}})
    assert [g["id"] for g in await listed(client, unfinished=True)] == [session_id]
    await services.tasks.drain()


async def test_loading_a_game_rates_moves_whose_rating_was_lost(client, services, fake_engine):
    engine = fake_engine(FlatAnalyser())
    state = await start(client, pgn="1. e4 e5 2. Nf3 Nc6 *")
    await services.tasks.drain()
    game_id = uuid.UUID(state["game"]["id"])

    async def lose_ratings(plies, age):
        async with services.sessionmaker() as session:
            await session.execute(
                update(GameMove)
                .where(GameMove.game_id == game_id, GameMove.ply.in_(plies))
                .values(classification=None, created_at=func.now() - age)
            )
            await session.commit()

    async def unrated():
        async with services.sessionmaker() as session:
            return list(
                await session.scalars(
                    select(GameMove.ply).where(
                        GameMove.game_id == game_id, GameMove.classification.is_(None)
                    )
                )
            )

    # Recent: its rating may still be on the way.
    await lose_ratings([4], timedelta(seconds=20))
    await client.get(f"/coach/sessions/{state['id']}")
    await services.tasks.drain()
    assert await unrated() == [4]

    # Old: rated again, in one run however often the game is loaded meanwhile.
    await lose_ratings([3, 4], timedelta(minutes=5))
    engine.delay = 0.05
    async with services.broker.subscribe(str(game_id)) as queue:
        for _ in range(3):
            await client.get(f"/coach/sessions/{state['id']}")
        await services.tasks.drain()
        events = [queue.get_nowait() for _ in range(queue.qsize())]
    assert await unrated() == []
    assert [e.data["ply"] for e in events if e.name == "move_rated"] == [3, 4]
    assert services.rating_games == set()
