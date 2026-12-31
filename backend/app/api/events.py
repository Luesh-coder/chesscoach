"""Server-sent events: what the coach endpoints stream to the client.

Each event has a name and a JSON object. ``frontend/src/api/events.ts`` mirrors these shapes;
change both together.

=========== =================================================================================
status      ``{text}``: what the server is doing ("Analysing the move").
move_played ``{ply, san, uci, by, fen_before, fen_after, rating}``: a move was added to the
            game (``rating`` is null until its ``move_rated`` arrives).
move_rated  ``{ply, uci, fen_before, classification, mover_win_pct_before,
            mover_win_pct_after, brilliant, best_move, sacrifice}``: evaluate_move's
            judgement of a move.
game_over   ``{result, termination}`` (``termination`` is "resignation" when the player resigned).
rating_done ``{game_id}``: every imported move has been rated.
walkthrough deep_analysis's output (``move``, ``mover``, ``verdict``, ``sacrifice``, ``threat``,
            ``defences``, ``line``, ``conversion``, ``payoff``, ``key_moments``, ...) plus
            ``{game_ply, band, mover_role, positions, headline, steps: [{ply, kinds, template,
            motifs}], quiz_plies}``: everything the walkthrough needs except the narration.
narration   ``{game_ply, headline, steps: [{ply, text}], takeaway, check_status, source}``.
text        ``{text, check_status, positions, answer}``: the coach's answer to a question.
            ``text`` is plain; ``answer`` is the same answer laid out (null for the plain
            fallbacks): ``{summary, points: [{text, board, line}], next_step, lesson}``, where
            ``board`` is ``{fen, arrows: [{from, to}], highlights}`` or null and ``line`` is
            ``{start_fen, steps: [{san, uci, by, fen, note}]}`` or null (``fen`` is the
            position after the step's move; ``by`` is "user" or "coach").
quiz_result ``{game_ply, line_ply, correct, guess: {san, uci, mover_win_pct,
            classification}, answer: {san, uci, mover_win_pct}, text}``.
error       ``{code, message}``.
done        ``{}``: the response is complete.
=========== =================================================================================

Coach texts (``headline``, ``steps[].text``, ``template``, ``takeaway``, ``text`` and the texts
in ``answer``) write moves
as ``[[move:SAN|pos:N]]``, N being a key of the event's ``positions`` (for ``text``) or of the
walkthrough's.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Event:
    name: str
    data: dict[str, Any]

    def sse(self) -> dict[str, str]:
        """The form sse-starlette sends."""
        return {"event": self.name, "data": json.dumps(self.data, separators=(",", ":"))}


def status(text: str) -> Event:
    return Event("status", {"text": text})


def error(code: str, message: str) -> Event:
    return Event("error", {"code": code, "message": message})


def done() -> Event:
    return Event("done", {})


class EventError(Exception):
    """A failure the client is told about as an ``error`` event, with a stable ``code``."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def event(self) -> Event:
        return Event("error", {"code": self.code, "message": self.message, **self.details})


Emit = Callable[[Event], None]
Producer = Callable[[Emit], Awaitable[None]]


async def merge(*producers: Producer) -> AsyncIterator[Event]:
    """Run producers concurrently and yield their events as they come. A producer that fails
    sends an ``error`` event instead of breaking the stream; the others carry on."""
    queue: asyncio.Queue[Event | None] = asyncio.Queue()

    async def run(producer: Producer) -> None:
        try:
            await producer(queue.put_nowait)
        except EventError as exc:
            queue.put_nowait(exc.event())
        except Exception:
            logger.exception("event producer failed")
            queue.put_nowait(error("internal_error", "something went wrong"))
        finally:
            queue.put_nowait(None)

    tasks = [asyncio.create_task(run(p)) for p in producers]
    remaining = len(tasks)
    try:
        while remaining:
            event = await queue.get()
            if event is None:
                remaining -= 1
            else:
                yield event
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
