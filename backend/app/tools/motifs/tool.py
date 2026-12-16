"""The ``detect_motifs`` tool."""

from __future__ import annotations

from typing import Literal

import chess
from pydantic import Field

from app.tools.context import TurnContext
from app.tools.features import color_name
from app.tools.motifs.detectors import detect
from app.tools.registry import registry
from app.tools.schemas import (
    FEN,
    MoveText,
    PositionRef,
    SideToMove,
    ToolInput,
    ToolInputError,
    ToolOutput,
    parse_move,
)

MAX_LINE = 12


class DetectMotifsInput(ToolInput):
    fen: FEN
    line: list[MoveText] = Field(
        min_length=1,
        max_length=MAX_LINE,
        description=(
            "Moves played in order from the position, in SAN or UCI: an engine line, a puzzle "
            "solution, or moves from a game."
        ),
    )


class MotifOut(ToolOutput):
    theme: str  # a Lichess puzzle theme key
    ply: int  # 1-based index of the move in the line
    move: str  # SAN
    by: SideToMove
    position: PositionRef  # the position before the move: cite it as [[move:<move>|pos:<id>]]
    squares: dict[str, str | list[str]]
    summary: str


class DetectMotifsOutput(ToolOutput):
    position: PositionRef
    line: list[str]  # SAN
    motifs: list[MotifOut]
    ends_in: Literal["checkmate", "stalemate"] | None


@registry.tool(timeout_s=2)
async def detect_motifs(args: DetectMotifsInput, ctx: TurnContext) -> DetectMotifsOutput:
    """Name the tactics in a line of moves: fork, pin, skewer, discoveredAttack,
    discoveredCheck, doubleCheck, hangingPiece (winning a piece for nothing), sacrifice (giving up
    at least 2 points that the opponent takes), and at the end of the line mate,
    mateIn1..mateIn5, backRankMate, smotheredMate. Each motif says which move
    created it, which side, the squares involved and a one-line summary. Rule-based, not an
    engine: check the line itself with analyze_position or evaluate_move. Use the theme names
    to talk about tactics, and only name tactics this tool reports."""
    boards = [chess.Board(args.fen)]
    moves: list[chess.Move] = []
    for ply, text in enumerate(args.line, start=1):
        board = boards[-1]
        try:
            move = parse_move(board, text)
        except ToolInputError as exc:
            raise ToolInputError(
                "illegal_move",
                f"move {ply} of the line ({text!r}) is not legal in the position it is played in",
                ply=ply,
                legal_moves=exc.details.get("legal_moves", []),
            ) from None
        moves.append(move)
        after = board.copy(stack=False)
        after.push(move)
        boards.append(after)

    line = [boards[i].san(move) for i, move in enumerate(moves)]
    final = boards[-1]
    ends_in = "checkmate" if final.is_checkmate() else "stalemate" if final.is_stalemate() else None
    motifs = [
        MotifOut(
            theme=m.theme,
            ply=m.ply,
            move=m.move,
            by=color_name(m.by),
            position=PositionRef.from_board(boards[m.ply - 1]),
            squares=m.squares,
            summary=m.summary,
        )
        for m in detect(boards[0], moves)
    ]
    return DetectMotifsOutput(
        position=PositionRef.from_board(boards[0]), line=line, motifs=motifs, ends_in=ends_in
    )
