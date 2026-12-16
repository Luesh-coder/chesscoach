from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Game(Base):
    """A game against the coach, possibly started from an imported PGN or a FEN."""

    __tablename__ = "games"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(Text)  # "play" or "pgn"
    start_fen: Mapped[str] = mapped_column(Text)
    # A few PGN headers (see games.pgn.KEPT_HEADERS). Untrusted text: never sent to the LLM.
    headers: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    user_color: Mapped[str] = mapped_column(Text)  # "white" or "black"
    opponent_rating: Mapped[int] = mapped_column(SmallInteger)  # the coach's playing strength
    result: Mapped[str | None] = mapped_column(Text)  # "1-0", "0-1", "1/2-1/2"
    termination: Mapped[str | None] = mapped_column(Text)  # "checkmate", "stalemate", ...
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint("source IN ('play', 'pgn')", name="source"),
        CheckConstraint("user_color IN ('white', 'black')", name="user_color"),
        Index("ix_games_user_id", "user_id"),
    )


class GameMove(Base):
    """One ply of a game and, once rated, evaluate_move's judgement of it.

    The rating columns stay empty until the rating arrives; they are only written while the
    row still holds the same move from the same position, so a takeback that replaced the move
    can't receive a stale rating.
    """

    __tablename__ = "game_moves"

    game_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("games.id", ondelete="CASCADE"), primary_key=True
    )
    ply: Mapped[int] = mapped_column(Integer, primary_key=True)  # 1 is the first move played
    uci: Mapped[str] = mapped_column(Text)
    san: Mapped[str] = mapped_column(Text)
    by: Mapped[str] = mapped_column(Text)  # "user", "coach", or "opponent" (imported games)
    fen_before: Mapped[str] = mapped_column(Text)
    classification: Mapped[str | None] = mapped_column(Text)
    mover_win_pct_before: Mapped[float | None] = mapped_column(Double)
    mover_win_pct_after: Mapped[float | None] = mapped_column(Double)
    evaluation: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # evaluate_move's output
    fingerprint: Mapped[str | None] = mapped_column(Text)  # the engine that rated it
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (CheckConstraint("by IN ('user', 'coach', 'opponent')", name="by"),)
