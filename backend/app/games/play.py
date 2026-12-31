"""The move cycle of a game against the coach.

``play_user_move`` saves the player's move and streams the turn:

1. ``move_played`` for the player's move;
2. ``move_played`` for the coach's reply;
3. ``game_over`` when a move ends the game.

The stream ends as soon as the coach has moved, so the player can move again at once. Ratings
take seconds, so both moves are rated in the background (``rate_in_background``): each
``move_rated`` goes to the session's event stream (``Services.broker``, topic = game id), as
for an imported game. Every move goes through the registry's ``evaluate_move``, so ratings are
cached and match ``deep_analysis``'s verdict exactly. When a move is rated brilliant,
``deep_analysis`` runs in the background too, so the walkthrough is ready before the player
clicks.

One turn per game runs at a time (``Services.game_lock``); ratings run outside it. Playing at
an earlier ply replaces the moves from there on: that is how takebacks and "play on from here"
work. A rating that finishes after its move was replaced is dropped.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal

import chess
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.events import Emit, Event, EventError, merge
from app.games.opponent import pick_reply, seed_for
from app.models import Game, GameMove
from app.services import Services
from app.tools.context import TurnContext
from app.tools.engine.pool import get_engine_pool
from app.tools.registry import registry
from app.tools.schemas import ToolInputError, parse_move

logger = logging.getLogger(__name__)

Role = Literal["user", "coach", "opponent"]


class PlayError(EventError):
    """A move or request the game can't take."""


def color_name(color: chess.Color) -> str:
    return "white" if color == chess.WHITE else "black"


@dataclass
class GameView:
    game: Game
    moves: list[GameMove]  # by ply

    @property
    def user_color(self) -> chess.Color:
        return chess.WHITE if self.game.user_color == "white" else chess.BLACK

    def board(self, plies: int | None = None) -> chess.Board:
        """The position after the first ``plies`` moves (all of them by default)."""
        board = chess.Board(self.game.start_fen)
        for row in self.moves[: len(self.moves) if plies is None else plies]:
            board.push(chess.Move.from_uci(row.uci))
        return board

    def role(self, color: chess.Color) -> Role:
        """Who plays ``color`` from now on: the user, or the coach."""
        return "user" if color == self.user_color else "coach"


async def load_game(session: AsyncSession, game_id: uuid.UUID) -> GameView:
    game = await session.get(Game, game_id)
    if game is None:
        raise PlayError("not_found", "no such game")
    rows = await session.scalars(
        select(GameMove).where(GameMove.game_id == game_id).order_by(GameMove.ply)
    )
    return GameView(game=game, moves=list(rows))


def move_out(row: GameMove) -> dict[str, Any]:
    """A move as the client sees it, with its rating once there is one."""
    board = chess.Board(row.fen_before)
    board.push(chess.Move.from_uci(row.uci))
    out: dict[str, Any] = {
        "ply": row.ply,
        "san": row.san,
        "uci": row.uci,
        "by": row.by,
        "fen_before": row.fen_before,
        "fen_after": board.fen(),
        "rating": None,
    }
    if row.classification is not None:
        out["rating"] = rating_out(row.ply, row.evaluation or {})
    return out


def rating_out(ply: int, evaluation: dict[str, Any]) -> dict[str, Any]:
    return {
        "ply": ply,
        "uci": evaluation.get("uci"),
        "fen_before": (evaluation.get("position") or {}).get("fen"),
        "classification": evaluation.get("classification"),
        "mover_win_pct_before": evaluation.get("mover_win_pct_before"),
        "mover_win_pct_after": evaluation.get("mover_win_pct_after"),
        "brilliant": evaluation.get("classification") == "brilliant",
        "best_move": evaluation.get("best_move"),
        "sacrifice": evaluation.get("sacrifice"),
    }


def game_over_event(game: Game) -> Event:
    return Event("game_over", {"result": game.result, "termination": game.termination})


def _record_outcome(game: Game, board: chess.Board) -> bool:
    outcome = board.outcome(claim_draw=True)
    if outcome is None:
        return False
    game.result = outcome.result()
    game.termination = outcome.termination.name.lower()
    return True


def _new_row(game: Game, ply: int, board: chess.Board, move: chess.Move, by: Role) -> GameMove:
    return GameMove(
        game_id=game.id,
        ply=ply,
        uci=move.uci(),
        san=board.san(move),
        by=by,
        fen_before=board.fen(),
    )


async def _truncate(session: AsyncSession, view: GameView, ply: int) -> None:
    """Drop the moves from ``ply`` on, and the result they led to."""
    if ply <= len(view.moves):
        await session.execute(
            delete(GameMove).where(GameMove.game_id == view.game.id, GameMove.ply >= ply)
        )
        view.moves = view.moves[: ply - 1]
        view.game.result = None
        view.game.termination = None


def _resolve_ply(view: GameView, ply: int | None) -> int:
    if ply is None:
        return len(view.moves) + 1
    if not 1 <= ply <= len(view.moves) + 1:
        raise PlayError(
            "bad_ply", f"ply must be between 1 and {len(view.moves) + 1}", plies=len(view.moves)
        )
    return ply


def _is_over(view: GameView, ply: int, board: chess.Board) -> bool:
    """Whether no move can be played at ``ply``, from ``board``. A resigned game is over at its
    end only: playing from an earlier move takes the resignation back (``_truncate``)."""
    resigned = view.game.result is not None and ply > len(view.moves)
    return resigned or board.is_game_over(claim_draw=True)


# Rating


async def rate_move(
    services: Services, game_id: uuid.UUID, ply: int, fen_before: str, uci: str
) -> Event | None:
    """Rate one move with evaluate_move and store it. None if the move was replaced meanwhile
    or the engine failed (the move then just stays unrated)."""
    async with services.engines.take(2):  # evaluate_move runs two searches at once
        result = await registry.call(
            "evaluate_move", {"fen": fen_before, "move": uci}, TurnContext(max_tool_calls=1)
        )
    if not result.ok or result.output is None:
        assert result.error is not None
        logger.warning("rating ply %s of game %s failed: %s", ply, game_id, result.error.message)
        return None
    evaluation = result.output
    async with services.sessionmaker() as session:
        updated = await session.execute(
            update(GameMove)
            .where(
                GameMove.game_id == game_id,
                GameMove.ply == ply,
                GameMove.uci == uci,
                GameMove.fen_before == fen_before,
            )
            .values(
                classification=evaluation["classification"],
                mover_win_pct_before=evaluation["mover_win_pct_before"],
                mover_win_pct_after=evaluation["mover_win_pct_after"],
                evaluation=evaluation,
                fingerprint=registry.cache_namespace or None,
            )
        )
        await session.commit()
    if updated.rowcount == 0:
        return None
    return Event("move_rated", rating_out(ply, evaluation))


def prepare_deep_analysis(services: Services, fen: str, uci: str) -> None:
    """Run deep_analysis in the background, so the result is cached when the player clicks.
    A click that comes first waits for this run instead of starting a second one."""
    if registry.cache is None:
        return  # nothing would keep the result
    key = (fen, uci)
    if key in services.warmups:
        return

    async def run() -> None:
        result = await registry.call(
            "deep_analysis", {"fen": fen, "move": uci}, TurnContext(max_tool_calls=1)
        )
        if not result.ok and result.error is not None:
            logger.warning("preparing deep analysis failed: %s", result.error.message)

    task = services.tasks.spawn(run(), name=f"deep_analysis:{uci}")
    services.warmups[key] = task
    task.add_done_callback(lambda _: services.warmups.pop(key, None))


def rate_in_background(
    services: Services, game_id: uuid.UUID, ply: int, fen_before: str, uci: str
) -> None:
    """Rate a move after the turn, sending ``move_rated`` to the session's event stream, then
    prepare the deep analysis of a brilliant move."""

    async def run() -> None:
        event = await rate_move(services, game_id, ply, fen_before, uci)
        if event is None:
            return
        services.broker.publish(str(game_id), event)
        if event.data["brilliant"]:
            prepare_deep_analysis(services, fen_before, uci)

    services.tasks.spawn(run(), name=f"rate:{game_id}:{ply}")


# The cycle


async def _coach_turn(services: Services, game_id: uuid.UUID, emit: Emit) -> None:
    """If the coach is to move, pick and save its move; rate it in the background."""
    async with services.sessionmaker() as session:
        view = await load_game(session, game_id)
        board = view.board()
        ply = len(view.moves) + 1
        if _is_over(view, ply, board) or view.role(board.turn) != "coach":
            return
        # Urgent: the player waits for this move, and not for ratings queued before it.
        async with services.engines.take(1, urgent=True):
            pick = await pick_reply(
                get_engine_pool(), board, view.game.opponent_rating, seed_for(str(game_id), ply)
            )
        row = _new_row(view.game, ply, board, pick.move, "coach")
        session.add(row)
        after = board.copy(stack=False)
        after.push(pick.move)
        over = _record_outcome(view.game, after)
        await session.commit()
        game = view.game
    emit(Event("move_played", move_out(row)))
    if over:
        emit(game_over_event(game))
    rate_in_background(services, game_id, ply, row.fen_before, row.uci)


async def play_user_move(
    services: Services, game_id: uuid.UUID, uci: str, ply: int | None = None
) -> AsyncIterator[Event]:
    """The player's move (at ``ply``, replacing any moves from there on), then the coach's."""
    async with services.game_lock(str(game_id)):
        async with services.sessionmaker() as session:
            view = await load_game(session, game_id)
            ply = _resolve_ply(view, ply)
            board = view.board(ply - 1)
            if _is_over(view, ply, board):
                raise PlayError("game_over", "the game is over in this position")
            if view.role(board.turn) != "user":
                raise PlayError("not_your_turn", "it is the coach's move")
            try:
                move = parse_move(board, uci)
            except ToolInputError as exc:
                raise PlayError("illegal_move", exc.message, **exc.details) from None
            await _truncate(session, view, ply)
            row = _new_row(view.game, ply, board, move, "user")
            session.add(row)
            after = board.copy(stack=False)
            after.push(move)
            over = _record_outcome(view.game, after)
            await session.commit()
            game = view.game

        async def coach_replies(emit: Emit) -> None:
            await _coach_turn(services, game_id, emit)

        try:
            yield Event("move_played", move_out(row))
            if over:
                yield game_over_event(game)
            else:
                # merge, for one producer: a failure becomes an error event, as elsewhere.
                async for event in merge(coach_replies):
                    yield event
        finally:
            # After the coach's pick, so the two never compete for an engine; and even if the
            # client went away, since the move is saved.
            rate_in_background(services, game_id, ply, row.fen_before, row.uci)


async def resign_game(services: Services, game_id: uuid.UUID) -> AsyncIterator[Event]:
    """The player gives up a game against the coach."""
    async with services.game_lock(str(game_id)), services.sessionmaker() as session:
        view = await load_game(session, game_id)
        game = view.game
        if game.source != "play" or not any(row.by == "user" for row in view.moves):
            raise PlayError("cannot_resign", "there is no game against the coach to resign yet")
        if _is_over(view, len(view.moves) + 1, view.board()):
            raise PlayError("game_over", "the game is already over")
        game.result = "0-1" if view.user_color == chess.WHITE else "1-0"
        game.termination = "resignation"
        await session.commit()
    yield game_over_event(game)


async def play_coach_move(
    services: Services, game_id: uuid.UUID, ply: int | None = None
) -> AsyncIterator[Event]:
    """Ask the coach to move: at the start, or after going back to a position where the coach
    is to move (``ply``, replacing any moves from there on)."""
    async with services.game_lock(str(game_id)):
        async with services.sessionmaker() as session:
            view = await load_game(session, game_id)
            ply = _resolve_ply(view, ply)
            board = view.board(ply - 1)
            if _is_over(view, ply, board):
                raise PlayError("game_over", "the game is over in this position")
            if view.role(board.turn) != "coach":
                raise PlayError("your_turn", "it is your move")
            await _truncate(session, view, ply)
            await session.commit()

        async def coach_moves(emit: Emit) -> None:
            await _coach_turn(services, game_id, emit)

        async for event in merge(coach_moves):
            yield event
