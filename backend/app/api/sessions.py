"""Coach sessions: a game against the coach, with ratings, walkthroughs and questions.

``POST /coach/sessions``                 start one, from the start position, a FEN or a PGN.
``GET /coach/sessions``                   the player's games, the last played first.
``GET /coach/sessions/{id}``              its state: the game, every move with its rating, and
                                          the conversation.
``GET /coach/sessions/{id}/events``       server-sent events for work in the background: every
                                          move's rating (``move_rated``), and ``rating_done``
                                          when an imported game is rated.
``GET /coach/sessions/{id}/review``       a finished game's review: grades, a game Elo, and the
                                          player's mistakes with better moves.
``POST .../{id}/review/summary``          Claude's summary of the review, written once.
``POST .../{id}/review/retry``            the player's second try at one of the mistakes.
``POST /coach/sessions/{id}/messages``    a question (``text``, with ``ply`` when it is
                                          about an earlier move) or a board event; the reply
                                          streams as server-sent events (``app.api.events``),
                                          ending with ``done``. A move's stream ends once the
                                          coach has replied; ratings come on ``/events``.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

import chess
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette import EventSourceResponse

from app.api import events
from app.api.deps import ServicesDep, UserDep
from app.api.events import Event, EventError
from app.coach.claims import strip_tags
from app.coach.deep import deep_analysis_flow
from app.coach.levels import Level
from app.coach.loop import AskTurn, GameContext, ask_flow
from app.coach.quiz import quiz_result
from app.coach.records import add_message
from app.coach.review import retry_move, saved_summary, write_summary
from app.games.opponent import clamp_rating
from app.games.pgn import MAX_PGN_BYTES, PgnError, import_fen, import_pgn
from app.games.play import (
    GameView,
    PlayError,
    load_game,
    move_out,
    play_coach_move,
    play_user_move,
    resign_game,
)
from app.games.rating import rate_unrated_moves
from app.games.review import Review, build_review
from app.models import CoachMessage, CoachSession, Game, GameMove, LearnerProfile
from app.services import Services

router = APIRouter(prefix="/coach/sessions", tags=["coach"])

Rating = Annotated[int, Field(ge=100, le=3500)]
UCI = Annotated[str, Field(min_length=2, max_length=10)]
HISTORY_KINDS = ("text",)
SHOWN_KINDS = ("text", "board_event", "narration")
LISTED_GAMES = 20
# Still unrated after this long: the rating was lost (the server stopped, or the engine failed).
RATING_LOST_AFTER = timedelta(minutes=2)


# Requests


class CreateSession(BaseModel):
    mode: Literal["sparring"] = "sparring"
    pgn: str | None = Field(default=None, max_length=MAX_PGN_BYTES)
    start_fen: str | None = Field(default=None, max_length=100)
    user_color: Literal["white", "black"] = "white"
    opponent_rating: Rating | None = None  # the coach's strength; default: the player's level
    rating: Rating | None = None  # the player's own rating, saved to their profile

    @model_validator(mode="after")
    def one_start(self) -> CreateSession:
        if self.pgn and self.start_fen:
            raise ValueError("give a PGN or a FEN, not both")
        return self


class MoveEvent(BaseModel):
    type: Literal["move"]
    uci: UCI
    ply: int | None = Field(default=None, ge=1)  # play here, replacing later moves


class CoachMoveEvent(BaseModel):
    type: Literal["coach_move"]
    ply: int | None = Field(default=None, ge=1)


class ResignEvent(BaseModel):
    type: Literal["resign"]


class DeepAnalysisEvent(BaseModel):
    type: Literal["deep_analysis"]
    ply: int = Field(ge=1)


class QuizGuessEvent(BaseModel):
    type: Literal["quiz_guess"]
    ply: int = Field(ge=1)
    line_ply: int = Field(ge=2)
    uci: UCI


BoardEvent = Annotated[
    MoveEvent | CoachMoveEvent | ResignEvent | DeepAnalysisEvent | QuizGuessEvent,
    Field(discriminator="type"),
]


class PostMessage(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=2000)
    ply: int | None = Field(default=None, ge=0)  # the earlier move asked about; 0: the start
    board_event: BoardEvent | None = None

    @model_validator(mode="after")
    def exactly_one(self) -> PostMessage:
        if (self.text is None) == (self.board_event is None):
            raise ValueError("send either text or a board_event")
        if self.ply is not None and self.text is None:
            raise ValueError("ply goes with text; a board_event has its own")
        return self


# Loading


async def _load(services: Services, session_id: uuid.UUID, user_id: uuid.UUID) -> CoachSession:
    async with services.sessionmaker() as session:
        coach_session = await session.get(CoachSession, session_id)
    if coach_session is None or coach_session.user_id != user_id or coach_session.game_id is None:
        raise HTTPException(status_code=404, detail="no such session")
    return coach_session


async def player_level(services: Services, user_id: uuid.UUID, game: Game) -> Level:
    async with services.sessionmaker() as session:
        profile = await session.get(LearnerProfile, user_id)
    elo_header = "WhiteElo" if game.user_color == "white" else "BlackElo"
    try:
        pgn_elo = int((game.headers or {}).get(elo_header, ""))
    except ValueError:
        pgn_elo = None
    return Level.from_sources(profile.rating_est if profile else None, pgn_elo)


def _to_move(view: GameView) -> str | None:
    board = view.board()
    if view.game.result is not None or board.is_game_over(claim_draw=True):
        return None
    return view.role(board.turn)


async def session_state(services: Services, coach_session: CoachSession) -> dict[str, Any]:
    assert coach_session.game_id is not None
    async with services.sessionmaker() as session:
        view = await load_game(session, coach_session.game_id)
        messages = list(
            await session.scalars(
                select(CoachMessage)
                .where(
                    CoachMessage.session_id == coach_session.id,
                    CoachMessage.kind.in_(SHOWN_KINDS),
                )
                .order_by(CoachMessage.id)
            )
        )
    game = view.game
    level = await player_level(services, coach_session.user_id, game)
    return {
        "id": str(coach_session.id),
        "mode": coach_session.mode,
        "status": coach_session.status,
        "level": {"rating": level.rating, "band": level.band},
        "game": {
            "id": str(game.id),
            "source": game.source,
            "start_fen": game.start_fen,
            "user_color": game.user_color,
            "opponent_rating": game.opponent_rating,
            "result": game.result,
            "termination": game.termination,
            "headers": game.headers or {},
            "moves": [move_out(row) for row in view.moves],
            "to_move": _to_move(view),
        },
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "kind": m.kind,
                "content": m.content,
                "data": m.data,
                "check_status": m.check_status,
                "created_at": m.created_at.isoformat(),
            }
            for m in messages
        ],
    }


async def _rate_lost_moves(services: Services, game_id: uuid.UUID) -> None:
    """Rate, in the background, moves whose rating never came."""
    async with services.sessionmaker() as session:
        lost = await session.scalar(
            select(GameMove.ply)
            .where(
                GameMove.game_id == game_id,
                GameMove.classification.is_(None),
                GameMove.created_at < func.now() - RATING_LOST_AFTER,
            )
            .limit(1)
        )
    if lost is not None:
        services.tasks.spawn(rate_unrated_moves(services, game_id), name=f"rate:{game_id}")


# Endpoints


@router.get("")
async def list_sessions(
    services: ServicesDep, user_id: UserDep, unfinished: bool = False
) -> dict[str, Any]:
    """The player's games with at least one move, the last played first; ``unfinished``: only
    those without a result."""
    newest = (
        select(
            GameMove.game_id,
            func.max(GameMove.ply).label("plies"),
            func.max(GameMove.created_at).label("played_at"),
        )
        .group_by(GameMove.game_id)
        .subquery()
    )
    query = (
        select(CoachSession, Game, GameMove, newest.c.played_at)
        .join(Game, Game.id == CoachSession.game_id)
        .join(newest, newest.c.game_id == Game.id)
        .join(GameMove, (GameMove.game_id == Game.id) & (GameMove.ply == newest.c.plies))
        .where(CoachSession.user_id == user_id)
        .order_by(newest.c.played_at.desc(), CoachSession.id)
        .limit(LISTED_GAMES)
    )
    if unfinished:
        query = query.where(Game.result.is_(None))
    async with services.sessionmaker() as session:
        rows = (await session.execute(query)).all()
    return {"sessions": [_listed(*row) for row in rows]}


def _listed(
    coach_session: CoachSession, game: Game, last: GameMove, played_at: datetime
) -> dict[str, Any]:
    board = chess.Board(last.fen_before)
    board.push(chess.Move.from_uci(last.uci))
    users_turn = board.turn == (game.user_color == "white")
    return {
        "id": str(coach_session.id),
        "source": game.source,
        "user_color": game.user_color,
        "opponent_rating": game.opponent_rating,
        "result": game.result,
        "plies": last.ply,
        "last_move": last.san,
        "fen": board.fen(),
        "to_move": None if game.result else "user" if users_turn else "coach",
        "played_at": played_at.isoformat(),
    }


@router.post("", status_code=201)
async def create_session(
    body: CreateSession, services: ServicesDep, user_id: UserDep
) -> dict[str, Any]:
    try:
        if body.pgn:
            imported = import_pgn(body.pgn)
        else:
            imported = import_fen(body.start_fen or chess.STARTING_FEN)
    except PgnError as exc:
        detail: dict[str, Any] = {"code": "bad_game", "message": str(exc)}
        if exc.ply is not None:
            detail["ply"] = exc.ply
        raise HTTPException(status_code=422, detail=detail) from None

    user_color = chess.WHITE if body.user_color == "white" else chess.BLACK
    async with services.sessionmaker() as session:
        if body.rating is not None:
            profile = await session.get(LearnerProfile, user_id)
            if profile is None:
                profile = LearnerProfile(user_id=user_id)
                session.add(profile)
            profile.rating_est = body.rating
            profile.rating_source = "self"
            profile.updated_at = datetime.now(UTC)
            await session.flush()
        game = Game(
            user_id=user_id,
            source="pgn" if body.pgn else "play",
            start_fen=imported.start_fen,
            headers=imported.headers or None,
            user_color=body.user_color,
        )
        level = await _level_for_new_game(session, user_id, imported.elo.get(user_color))
        game.opponent_rating = clamp_rating(body.opponent_rating or level.rating)
        session.add(game)
        await session.flush()
        board = chess.Board(imported.start_fen)
        for ply, move in enumerate(imported.moves, start=1):
            session.add(
                GameMove(
                    game_id=game.id,
                    ply=ply,
                    uci=move.uci(),
                    san=board.san(move),
                    by="user" if board.turn == user_color else "opponent",
                    fen_before=board.fen(),
                )
            )
            board.push(move)
        outcome = board.outcome(claim_draw=True)
        if outcome is not None:
            game.result = outcome.result()
            game.termination = outcome.termination.name.lower()
        coach_session = CoachSession(user_id=user_id, mode=body.mode, game_id=game.id, state={})
        session.add(coach_session)
        await session.commit()

    if imported.moves:
        services.tasks.spawn(rate_unrated_moves(services, game.id), name=f"rate:{game.id}")
    return await session_state(services, coach_session)


async def _level_for_new_game(
    session: AsyncSession, user_id: uuid.UUID, pgn_elo: int | None
) -> Level:
    profile = await session.get(LearnerProfile, user_id)
    return Level.from_sources(profile.rating_est if profile else None, pgn_elo)


@router.get("/{session_id}")
async def get_session(
    session_id: uuid.UUID, services: ServicesDep, user_id: UserDep
) -> dict[str, Any]:
    coach_session = await _load(services, session_id, user_id)
    assert coach_session.game_id is not None
    await _rate_lost_moves(services, coach_session.game_id)
    return await session_state(services, coach_session)


async def _review(services: Services, coach_session: CoachSession) -> tuple[Review, Level]:
    assert coach_session.game_id is not None
    async with services.sessionmaker() as session:
        view = await load_game(session, coach_session.game_id)
    if view.game.result is None:
        raise HTTPException(
            status_code=409,
            detail={"code": "not_finished", "message": "a game is reviewed once it is over"},
        )
    level = await player_level(services, coach_session.user_id, view.game)
    return build_review(view), level


@router.get("/{session_id}/review")
async def get_review(
    session_id: uuid.UUID, services: ServicesDep, user_id: UserDep
) -> dict[str, Any]:
    review, level = await _review(services, await _load(services, session_id, user_id))
    return review.as_dict() | {"summary": await saved_summary(services, review, level)}


@router.post("/{session_id}/review/summary")
async def post_review_summary(
    session_id: uuid.UUID, services: ServicesDep, user_id: UserDep
) -> dict[str, Any]:
    """The summary, or null when Claude can't write one (``reason`` says why)."""
    review, level = await _review(services, await _load(services, session_id, user_id))
    if review.unrated:
        raise HTTPException(
            status_code=409,
            detail={"code": "not_rated", "message": "the game's moves are still being rated"},
        )
    summary, reason = await write_summary(services, review, level, user_id, session_id)
    return {"summary": summary, "reason": reason}


class RetryMove(BaseModel):
    ply: int = Field(ge=1)
    uci: UCI


@router.post("/{session_id}/review/retry")
async def post_review_retry(
    session_id: uuid.UUID, body: RetryMove, services: ServicesDep, user_id: UserDep
) -> dict[str, Any]:
    review, _ = await _review(services, await _load(services, session_id, user_id))
    try:
        return await retry_move(services, review, body.ply, body.uci)
    except EventError as exc:
        detail = {"code": exc.code, "message": exc.message, **exc.details}
        raise HTTPException(status_code=422, detail=detail) from None


@router.get("/{session_id}/events")
async def session_events(
    session_id: uuid.UUID, services: ServicesDep, user_id: UserDep
) -> EventSourceResponse:
    coach_session = await _load(services, session_id, user_id)

    async def stream() -> AsyncIterator[dict[str, str]]:
        async with services.broker.subscribe(str(coach_session.game_id)) as queue:
            while True:
                yield (await queue.get()).sse()

    return EventSourceResponse(stream(), ping=15)


@router.post("/{session_id}/messages")
async def post_message(
    session_id: uuid.UUID, body: PostMessage, services: ServicesDep, user_id: UserDep
) -> EventSourceResponse:
    coach_session = await _load(services, session_id, user_id)
    game_id = coach_session.game_id
    assert game_id is not None

    async def reply() -> AsyncIterator[Event]:
        event = body.board_event
        if isinstance(event, MoveEvent):
            async for e in play_user_move(services, game_id, event.uci, event.ply):
                yield e
            return
        if isinstance(event, CoachMoveEvent):
            async for e in play_coach_move(services, game_id, event.ply):
                yield e
            return
        if isinstance(event, ResignEvent):
            async for e in resign_game(services, game_id):
                yield e
            return

        async with services.sessionmaker() as session:
            game = await session.get(Game, game_id)
        assert game is not None
        level = await player_level(services, user_id, game)
        if event is not None:
            await add_message(
                services.sessionmaker,
                session_id,
                role="user",
                kind="board_event",
                data=event.model_dump(),
            )
        if isinstance(event, DeepAnalysisEvent):
            async for e in deep_analysis_flow(
                services,
                game_id=game_id,
                game_ply=event.ply,
                level=level,
                user_id=user_id,
                session_id=session_id,
            ):
                yield e
        elif isinstance(event, QuizGuessEvent):
            yield await quiz_result(
                services,
                game_id=game_id,
                game_ply=event.ply,
                line_ply=event.line_ply,
                guess=event.uci,
                level=level,
            )
        else:
            assert body.text is not None
            turn = await _ask_turn(services, coach_session, game, body.text, level, body.ply)
            about = None if body.ply is None else {"ply": body.ply, "label": turn.game.label}
            await add_message(
                services.sessionmaker,
                session_id,
                role="user",
                kind="text",
                content=body.text,
                data=about,
            )
            async for e in ask_flow(turn):
                yield e

    async def stream() -> AsyncIterator[dict[str, str]]:
        try:
            async for event in reply():
                yield event.sse()
        except EventError as exc:
            yield exc.event().sse()
        yield events.done().sse()

    return EventSourceResponse(stream(), ping=15)


async def _ask_turn(
    services: Services,
    coach_session: CoachSession,
    game: Game,
    text: str,
    level: Level,
    ply: int | None = None,
) -> AskTurn:
    async with services.sessionmaker() as session:
        view = await load_game(session, game.id)
        rows = list(
            await session.scalars(
                select(CoachMessage)
                .where(
                    CoachMessage.session_id == coach_session.id,
                    CoachMessage.kind.in_(HISTORY_KINDS),
                )
                .order_by(CoachMessage.id)
            )
        )
    if ply is not None and ply > len(view.moves):
        raise PlayError("bad_ply", f"the game has only {len(view.moves)} moves")
    return AskTurn(
        services,
        GameContext(
            start_fen=game.start_fen,
            moves_san=[row.san for row in view.moves],
            user_color=game.user_color,
            ply=ply,
        ),
        text,
        level,
        history=_history(rows),
        user_id=coach_session.user_id,
        session_id=coach_session.id,
    )


def _history(rows: list[CoachMessage]) -> list[dict[str, str]]:
    """Earlier questions and answers as alternating plain-text turns. Move tags are stripped:
    their position ids belonged to their own turn. A question about an earlier move says which."""
    out: list[dict[str, str]] = []
    for row in rows:
        if not row.content:
            continue
        content = strip_tags(row.content) if row.role == "assistant" else row.content
        if row.role == "user" and (label := (row.data or {}).get("label")):
            content = f"(About {label}) {content}"
        expected = "user" if not out or out[-1]["role"] == "assistant" else "assistant"
        if row.role == expected:
            out.append({"role": row.role, "content": content})
        elif row.role == "user":  # a question that got no answer: keep the newer one
            out[-1] = {"role": "user", "content": content}
    if out and out[-1]["role"] == "user":
        out.pop()  # the turn being answered now is added by the loop itself
    return out
