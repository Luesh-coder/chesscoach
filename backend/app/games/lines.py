"""An engine line laid out for the client to step through ("Walk me through it")."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import chess


def line_out(
    start_fen: str, moves: Sequence[str], notes: Sequence[str], user_color: str
) -> dict[str, Any]:
    """``moves`` (SAN, played from ``start_fen``), each with its note ("" for none), who plays it
    and the position after it."""
    board = chess.Board(start_fen)
    steps = []
    for san, note in zip(moves, notes, strict=True):
        move = board.parse_san(san)
        white = board.turn == chess.WHITE
        by = "user" if white == (user_color == "white") else "coach"
        step = {"san": board.san(move), "uci": move.uci(), "by": by}
        board.push(move)
        steps.append({**step, "fen": board.fen(), "note": note})
    return {"start_fen": chess.Board(start_fen).fen(), "steps": steps}
