from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Double, Index, Integer, SmallInteger, Text, func, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Puzzle(Base):
    """A Lichess puzzle, stored as in the Lichess dump.

    ``fen`` is the position *before* the opponent's move; ``moves[0]`` is that move, and the
    solver's solution starts at ``moves[1]``. ``app.puzzles.bank.puzzle_start`` turns this into
    the position the solver sees.
    """

    __tablename__ = "puzzles"

    id: Mapped[str] = mapped_column(Text, primary_key=True)  # Lichess PuzzleId
    fen: Mapped[str] = mapped_column(Text)
    moves: Mapped[list[str]] = mapped_column(ARRAY(Text))  # UCI
    rating: Mapped[int] = mapped_column(SmallInteger)
    rating_deviation: Mapped[int] = mapped_column(SmallInteger)
    popularity: Mapped[int] = mapped_column(SmallInteger)  # -100..100
    nb_plays: Mapped[int] = mapped_column(Integer)
    themes: Mapped[list[str]] = mapped_column(ARRAY(Text))  # Lichess theme keys
    opening_tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    game_url: Mapped[str | None] = mapped_column(Text)
    # Uniform in [0, 1), for cheap random sampling: see app.puzzles.bank.sample_puzzles.
    random_key: Mapped[float] = mapped_column(Double, server_default=text("random()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_puzzles_themes", "themes", postgresql_using="gin"),
        Index("ix_puzzles_rating", "rating"),
        Index("ix_puzzles_random_key", "random_key"),
    )
