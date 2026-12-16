"""Shared types for the tool layer.

- ``FEN``, ``UciMove`` and ``MoveText``: argument types that check and normalise what the model
  sends. ``parse_move`` resolves a ``MoveText`` against a board.
- ``ToolInput`` / ``ToolOutput``: base classes for every tool's argument and result models.
- ``PositionRef``: a position a tool returned. The registry gives it a ``pos`` id for the turn.
- ``ToolError``, ``ToolInputError``, ``ToolResult``: how a call fails or succeeds.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal

import chess
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)

SideToMove = Literal["white", "black"]


def normalize_fen(fen: str) -> str:
    """Parse a FEN, reject positions that can't occur, and return python-chess's canonical form.

    Stockfish 19 exits on an invalid position, so every FEN bound for the engine must pass
    through here first. The canonical form also makes equal positions compare (and cache)
    equal: for example, an en passant square with no legal en passant capture is dropped.
    """
    try:
        board = chess.Board(fen)
    except ValueError as exc:
        raise ValueError(f"malformed FEN: {exc}") from None
    if not board.is_valid():
        problems = [
            flag.name.lower() for flag in chess.Status if flag.name and flag in board.status()
        ]
        raise ValueError(f"impossible position: {', '.join(problems) or 'invalid'}")
    return board.fen()


def side_to_move(board: chess.Board) -> SideToMove:
    return "white" if board.turn == chess.WHITE else "black"


FEN = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
    AfterValidator(normalize_fen),
    Field(description="Chess position in FEN notation."),
]


def _clean_move(value: Any) -> Any:
    # Runs before the pattern check, which would otherwise see the raw text.
    return value.strip().lower() if isinstance(value, str) else value


_UCI_PATTERN = r"^[a-h][1-8][a-h][1-8][qrbn]?$"

UciMove = Annotated[
    str,
    BeforeValidator(_clean_move),
    StringConstraints(pattern=_UCI_PATTERN),
    Field(description="Move in UCI notation, e.g. 'g1f3', or 'e7e8q' for a promotion."),
]

MoveText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=12),
    Field(
        description=(
            "A move in SAN ('Nf3', 'exd5', 'O-O', 'e8=Q') or UCI ('g1f3', 'e7e8q'), "
            "legal in the given position."
        )
    ),
]

_UCI_RE = re.compile(_UCI_PATTERN)
_ANNOTATION_RE = re.compile(r"[!?]+$")


def parse_move(board: chess.Board, text: str) -> chess.Move:
    """Resolve a move written in UCI or SAN against ``board``.

    Raises ``ToolInputError("illegal_move")`` listing the legal moves in SAN, so the model can
    correct itself. Null moves ('0000', '--') are refused: they aren't moves a player can make.
    """
    candidate = _ANNOTATION_RE.sub("", text.strip())  # "Nf3!?" -> "Nf3"
    move: chess.Move | None = None
    try:
        if _UCI_RE.fullmatch(candidate.lower()):
            move = board.parse_uci(candidate.lower())
        else:
            move = board.parse_san(candidate)
    except ValueError:
        move = None
    if not move:  # None, or the null move
        raise ToolInputError(
            "illegal_move",
            f"{text.strip()!r} is not a legal move in this position",
            legal_moves=sorted(board.san(m) for m in board.legal_moves),
        )
    return move


class ToolInput(BaseModel):
    """Base for tool arguments. Unknown arguments are rejected, and the schema says so."""

    model_config = ConfigDict(extra="forbid")


class ToolOutput(BaseModel):
    """Base for tool results."""

    model_config = ConfigDict(extra="forbid")


class PositionRef(BaseModel):
    """A position in a tool result.

    Handlers build these with ``PositionRef.from_board`` and leave ``pos`` empty; the registry
    fills it in from the turn's context. The model cites moves as ``[[move:Nf5|pos:3]]``.
    """

    model_config = ConfigDict(extra="forbid")

    pos: int | None = Field(
        default=None,
        description=(
            "Id of this position for the current turn. Cite moves as [[move:<SAN>|pos:<id>]]."
        ),
    )
    fen: str
    side_to_move: SideToMove

    @classmethod
    def from_board(cls, board: chess.Board) -> PositionRef:
        return cls(fen=board.fen(), side_to_move=side_to_move(board))


class ToolError(BaseModel):
    """What the model sees when a call fails.

    Codes raised by the registry: ``unknown_tool``, ``tool_not_available``, ``budget_exhausted``,
    ``invalid_arguments``, ``timeout``, ``internal_error``. Handlers add their own through
    ``ToolInputError``, e.g. ``illegal_move`` or ``unknown_position``.
    """

    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ToolInputError(Exception):
    """Raise from a handler when a call can't be served as asked (illegal move, unknown pos id).

    The registry turns it into a ``ToolError`` with the same code, message and details, so the
    model can correct itself. Anything else a handler raises is reported as ``internal_error``.
    """

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def to_error(self) -> ToolError:
        return ToolError(code=self.code, message=self.message, details=self.details)


class ToolResult(BaseModel):
    """One tool call, as logged on the turn context and stored in ``coach_messages``."""

    name: str
    call_id: str | None = None
    raw_arguments: Any = None
    arguments: dict[str, Any] | None = None  # validated and normalised; None if they failed
    output: dict[str, Any] | None = None
    error: ToolError | None = None
    cached: bool = False
    duration_ms: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None

    def content(self) -> str:
        """The JSON text returned to the model as the tool result."""
        payload = self.output if self.error is None else {"error": self.error.model_dump()}
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)
