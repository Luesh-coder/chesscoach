from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class CoachSession(Base):
    """A coaching session (design §6). Only mode "sparring" exists so far: a game vs the coach."""

    __tablename__ = "coach_sessions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    mode: Mapped[str] = mapped_column(Text)
    game_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("games.id", ondelete="SET NULL"))
    state: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    status: Mapped[str] = mapped_column(Text, server_default="active")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_coach_sessions_user_id", "user_id"),)


class CoachMessage(Base):
    """One entry of a session: a user message or board event, a tool call, or a coach answer.

    Tool calls and claim-check results are stored so any bad turn can be replayed (design §6).
    """

    __tablename__ = "coach_messages"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("coach_sessions.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(Text)  # "user", "assistant" or "tool"
    kind: Mapped[str] = mapped_column(Text)  # "text", "board_event", "narration", "tool_call"
    content: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # board event, narration, ...
    tool_name: Mapped[str | None] = mapped_column(Text)
    tool_args: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    tool_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    ui_events: Mapped[list[Any] | None] = mapped_column(JSONB)
    check_status: Mapped[str | None] = mapped_column(Text)  # "passed", "repaired", "fallback"
    check_details: Mapped[list[Any] | None] = mapped_column(JSONB)
    prompt_version: Mapped[int | None] = mapped_column(Integer)
    model: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_coach_messages_session_id", "session_id", "id"),)
