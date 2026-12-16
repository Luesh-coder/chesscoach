"""Per-turn state shared by the tools."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import chess

from app.tools.schemas import ToolInputError, ToolResult

DEFAULT_MAX_TOOL_CALLS = 6


@dataclass
class TurnContext:
    """State for one coach turn, passed to every tool as its second argument.

    The orchestrator makes a fresh one for each turn. It holds:

    * **Position ids.** Every position a tool returns is registered here and gets a small id,
      starting at 1 and stable for the turn. The model cites moves as ``[[move:Nf5|pos:3]]``
      and the claim checker looks ``pos`` up here. Registering the same position again returns
      the same id. Use ``start(initial_fen=...)`` so the session's current board is pos 1.
    * **The call budget.** At most ``max_tool_calls`` calls per turn (v1 section 4.1). The
      registry reserves a slot before each call, including calls that then fail.
    * **Allowed tools.** Mode playbooks offer a subset of tools; calls to others are refused.
    * **The call log.** Every call ends up in ``tool_calls``, for ``coach_messages`` and for
      replaying a bad turn.
    """

    session_id: str | None = None
    user_id: str | None = None
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS
    allowed_tools: frozenset[str] | None = None
    tool_calls: list[ToolResult] = field(default_factory=list)
    _fens: list[str] = field(default_factory=list, init=False, repr=False)
    _ids: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    _reserved: int = field(default=0, init=False, repr=False)

    @classmethod
    def start(cls, initial_fen: str | None = None, **kwargs: Any) -> TurnContext:
        """Create a context, registering the session's current position first so it is pos 1."""
        ctx = cls(**kwargs)
        if initial_fen is not None:
            ctx.register_position(initial_fen)
        return ctx

    # Positions

    def register_position(self, position: str | chess.Board) -> int:
        """Return the turn's id for this position, assigning the next id if it is new."""
        board = position if isinstance(position, chess.Board) else chess.Board(position)
        fen = board.fen()
        pos = self._ids.get(fen)
        if pos is None:
            self._fens.append(fen)
            pos = len(self._fens)
            self._ids[fen] = pos
        return pos

    def fen(self, pos: int) -> str:
        if not 1 <= pos <= len(self._fens):
            raise ToolInputError(
                "unknown_position",
                f"no position with id {pos} in this turn",
                known=list(range(1, len(self._fens) + 1)),
            )
        return self._fens[pos - 1]

    def board(self, pos: int) -> chess.Board:
        """A fresh board for position ``pos``; changing it doesn't affect the context."""
        return chess.Board(self.fen(pos))

    @property
    def positions(self) -> dict[int, str]:
        return dict(enumerate(self._fens, start=1))

    # Calls

    def allows(self, tool_name: str) -> bool:
        return self.allowed_tools is None or tool_name in self.allowed_tools

    def try_reserve_call(self) -> bool:
        """Take one call from the budget. Synchronous, so parallel calls can't overspend it."""
        if self._reserved >= self.max_tool_calls:
            return False
        self._reserved += 1
        return True

    @property
    def calls_remaining(self) -> int:
        return max(0, self.max_tool_calls - self._reserved)

    def record(self, result: ToolResult) -> None:
        self.tool_calls.append(result)
