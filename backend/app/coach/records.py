"""Storing what the coach does: session messages and LLM usage."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.coach.llm import LLMResponse
from app.models import CoachMessage, LlmUsage

logger = logging.getLogger(__name__)


async def add_message(
    sessionmaker: async_sessionmaker[AsyncSession],
    session_id: uuid.UUID | None,
    *,
    role: str,
    kind: str,
    content: str | None = None,
    **fields: Any,
) -> int | None:
    """Append one message to a coach session; returns its id (None without a session)."""
    if session_id is None:
        return None
    async with sessionmaker() as session:
        message = CoachMessage(
            session_id=session_id, role=role, kind=kind, content=content, **fields
        )
        session.add(message)
        await session.commit()
        return message.id


async def record_usage(
    sessionmaker: async_sessionmaker[AsyncSession],
    response: LLMResponse,
    *,
    route: str,
    user_id: uuid.UUID | None,
    session_id: uuid.UUID | None,
) -> None:
    """One ``llm_usage`` row per request. Never fails the turn: a lost row only costs a log."""
    try:
        async with sessionmaker() as session:
            session.add(
                LlmUsage(
                    user_id=user_id,
                    session_id=session_id,
                    route=route,
                    model=response.model,
                    input_tokens=response.usage.input_tokens,
                    output_tokens=response.usage.output_tokens,
                    cache_read_tokens=response.usage.cache_read_tokens,
                    cache_write_tokens=response.usage.cache_write_tokens,
                    cost_usd=response.usage.cost_usd(response.model),
                    latency_ms=response.latency_ms,
                    stop_reason=response.stop_reason,
                    details=response.details or None,
                )
            )
            await session.commit()
    except Exception:
        logger.exception("recording LLM usage failed")
