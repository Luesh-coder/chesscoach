"""Fakes shared by the game, coach and API tests."""

from __future__ import annotations

import asyncio
import uuid

import chess
from chess.engine import Cp, PovScore
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Game, GameMove, User


class FlatAnalyser:
    """Every legal move scores ``cp`` for the side to move; candidates come in UCI order and
    every line is one move long. Enough for the move cycle, which only needs legal moves."""

    def __init__(self, cp: int = 0, delay: float = 0.0) -> None:
        self.cp = cp
        self.delay = delay
        self.calls: list[dict] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def analyse(self, board, *, depth, multipv=1, root_moves=None):
        moves = (
            list(root_moves)
            if root_moves is not None
            else sorted(board.legal_moves, key=lambda m: m.uci())
        )
        self.calls.append({"fen": board.fen(), "multipv": multipv, "depth": depth})
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(self.delay)
            return [
                {"score": PovScore(Cp(self.cp), board.turn), "pv": [m], "depth": depth}
                for m in moves[:multipv]
            ]
        finally:
            self.in_flight -= 1


async def make_user(session: AsyncSession) -> uuid.UUID:
    user = User(display_name="Test player")
    session.add(user)
    await session.flush()
    return user.id


async def make_game(
    session: AsyncSession,
    *,
    start_fen: str = chess.STARTING_FEN,
    user_color: str = "white",
    opponent_rating: int = 1500,
    moves: list[str] = (),  # SAN, played from start_fen
    user_id: uuid.UUID | None = None,
) -> uuid.UUID:
    user_id = user_id or await make_user(session)
    game = Game(
        user_id=user_id,
        source="play",
        start_fen=chess.Board(start_fen).fen(),
        user_color=user_color,
        opponent_rating=opponent_rating,
    )
    session.add(game)
    await session.flush()
    board = chess.Board(start_fen)
    user = chess.WHITE if user_color == "white" else chess.BLACK
    for ply, san in enumerate(moves, start=1):
        move = board.parse_san(san)
        session.add(
            GameMove(
                game_id=game.id,
                ply=ply,
                uci=move.uci(),
                san=san,
                by="user" if board.turn == user else "coach",
                fen_before=board.fen(),
            )
        )
        board.push(move)
    await session.commit()
    return game.id
