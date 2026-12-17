"""The move cycle against Postgres and a fake engine."""

import chess
import pytest

from app.games.play import PlayError, load_game, play_coach_move, play_user_move, rate_move
from tests.games.fakes import FlatAnalyser, make_game
from tests.tools.deep.scripted import KBGVT, KBGVT_LINE, ScriptedAnalyser, script_line

pytestmark = pytest.mark.db


async def collect(events):
    return [event async for event in events]


def by_name(events, name):
    return [e.data for e in events if e.name == name]


def published(queue):
    """What the broker sent a subscriber so far."""
    events = []
    while not queue.empty():
        events.append(queue.get_nowait())
    return events


async def moves_of(services, game_id):
    async with services.sessionmaker() as session:
        return (await load_game(session, game_id)).moves


async def test_the_move_and_the_coachs_reply_are_played_then_rated(services, fake_engine):
    fake_engine(FlatAnalyser())
    async with services.sessionmaker() as session:
        game_id = await make_game(session)

    async with services.broker.subscribe(str(game_id)) as queue:
        events = await collect(play_user_move(services, game_id, "e2e4"))
        await services.tasks.drain()
        background = published(queue)

    # The turn is the two moves; their ratings come on the session's event stream.
    assert [e.name for e in events] == ["move_played", "move_played"]
    played = by_name(events, "move_played")
    assert [(m["ply"], m["by"]) for m in played] == [(1, "user"), (2, "coach")]
    rated = {r["ply"]: r for r in by_name(background, "move_rated")}
    assert set(rated) == {1, 2}
    assert all(r["classification"] in ("best", "good") for r in rated.values())
    coach_move = chess.Move.from_uci(played[1]["uci"])
    assert coach_move in chess.Board(played[1]["fen_before"]).legal_moves

    rows = await moves_of(services, game_id)
    assert [(r.ply, r.by) for r in rows] == [(1, "user"), (2, "coach")]
    assert all(r.classification and r.evaluation for r in rows)


async def test_the_turn_ends_before_the_ratings_and_the_player_can_move_again(
    services, fake_engine
):
    fake_engine(FlatAnalyser(delay=0.2))
    async with services.sessionmaker() as session:
        game_id = await make_game(session)

    events = await collect(play_user_move(services, game_id, "e2e4"))
    assert [e.name for e in events] == ["move_played", "move_played"]
    assert not services.game_lock(str(game_id)).locked()
    assert [r.classification for r in await moves_of(services, game_id)] == [None, None]

    # The next move doesn't wait for those ratings.
    events = await collect(play_user_move(services, game_id, "d2d4"))
    assert [(m["ply"], m["by"]) for m in by_name(events, "move_played")] == [
        (3, "user"),
        (4, "coach"),
    ]

    await services.tasks.drain()
    rows = await moves_of(services, game_id)
    assert len(rows) == 4 and all(r.classification for r in rows)


async def test_the_engines_are_shared_not_taken(services, fake_engine):
    analyser = fake_engine(FlatAnalyser(delay=0.01))
    async with services.sessionmaker() as session:
        game_id = await make_game(session)
    await collect(play_user_move(services, game_id, "e2e4"))
    await services.tasks.drain()
    assert analyser.max_in_flight <= services.engine_budget


async def test_illegal_moves_and_moves_out_of_turn_are_refused(services, fake_engine):
    fake_engine(FlatAnalyser())
    async with services.sessionmaker() as session:
        game_id = await make_game(session)
        black_game = await make_game(session, user_color="black")

    with pytest.raises(PlayError) as caught:
        await collect(play_user_move(services, game_id, "e2e5"))
    assert caught.value.code == "illegal_move" and "e4" in caught.value.details["legal_moves"]
    with pytest.raises(PlayError, match="coach's move"):
        await collect(play_user_move(services, black_game, "e7e5"))
    assert await moves_of(services, game_id) == []


async def test_the_coach_moves_first_when_the_player_has_black(services, fake_engine):
    fake_engine(FlatAnalyser())
    async with services.sessionmaker() as session:
        game_id = await make_game(session, user_color="black")

    events = await collect(play_coach_move(services, game_id))
    assert [(m["ply"], m["by"]) for m in by_name(events, "move_played")] == [(1, "coach")]
    with pytest.raises(PlayError, match="your move"):
        await collect(play_coach_move(services, game_id))
    reply = by_name(events, "move_played")[0]
    black_move = next(iter(chess.Board(reply["fen_after"]).legal_moves)).uci()
    events = await collect(play_user_move(services, game_id, black_move))
    assert [m["ply"] for m in by_name(events, "move_played")] == [2, 3]


async def test_playing_at_an_earlier_ply_replaces_the_rest(services, fake_engine):
    fake_engine(FlatAnalyser())
    async with services.sessionmaker() as session:
        game_id = await make_game(session, moves=["e4", "e5", "Nf3", "Nc6"])

    events = await collect(play_user_move(services, game_id, "d2d4", ply=3))
    assert [m["ply"] for m in by_name(events, "move_played")] == [3, 4]
    rows = await moves_of(services, game_id)
    assert [r.san for r in rows[:3]] == ["e4", "e5", "d4"] and len(rows) == 4

    with pytest.raises(PlayError) as caught:
        await collect(play_user_move(services, game_id, "e2e4", ply=9))
    assert caught.value.code == "bad_ply"


async def test_a_mate_ends_the_game_without_a_reply(services, fake_engine):
    fake_engine(FlatAnalyser())
    async with services.sessionmaker() as session:
        game_id = await make_game(session, start_fen="6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1")

    events = await collect(play_user_move(services, game_id, "a1a8"))
    assert [e.name for e in events][:2] == ["move_played", "game_over"]
    assert by_name(events, "game_over") == [{"result": "1-0", "termination": "checkmate"}]
    assert len(by_name(events, "move_played")) == 1
    with pytest.raises(PlayError, match="over"):
        await collect(play_user_move(services, game_id, "g8h8"))


async def test_a_rating_for_a_replaced_move_is_dropped(services, fake_engine):
    fake_engine(FlatAnalyser())
    async with services.sessionmaker() as session:
        game_id = await make_game(session, moves=["e4"])
    start = chess.Board().fen()
    assert await rate_move(services, game_id, 1, start, "d2d4") is None
    assert (await rate_move(services, game_id, 1, start, "e2e4")).name == "move_rated"


async def test_a_brilliant_move_gets_its_deep_analysis_ready(services, fake_engine, tool_cache):
    fake_engine(
        ScriptedAnalyser(script_line(KBGVT, KBGVT_LINE, 300, alternative_cp=-200), fallback=True)
    )
    async with services.sessionmaker() as session:
        game_id = await make_game(session, start_fen=KBGVT)

    async with services.broker.subscribe(str(game_id)) as queue:
        events = await collect(play_user_move(services, game_id, "Qxe7+"))
        await services.tasks.drain()
        background = published(queue)
    assert by_name(events, "move_played")[1]["san"] == "Kxe7"
    rated = {r["ply"]: r for r in by_name(background, "move_rated")}
    assert rated[1]["brilliant"] and rated[1]["sacrifice"]["points"] == 6
    assert any(":deep_analysis:" in key for key in tool_cache._entries)
