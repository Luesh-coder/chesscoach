"""Importing a PGN (or a FEN) to start a game against the coach from.

Only the main line's moves are kept. Comments, NAGs and variations are dropped: they are
untrusted text and never reach the LLM (design §4.4). Of the headers, a few are kept for
display, truncated; only the Elo values, parsed as integers, are ever used by the coach.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

import chess
import chess.pgn

from app.tools.schemas import normalize_fen

MAX_PGN_BYTES = 100_000
MAX_PLIES = 400
KEPT_HEADERS = ("Event", "Site", "Date", "White", "Black", "Result", "WhiteElo", "BlackElo")
MAX_HEADER_CHARS = 100


class PgnError(ValueError):
    def __init__(self, message: str, *, ply: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.ply = ply


@dataclass(frozen=True)
class ImportedGame:
    start_fen: str
    moves: list[chess.Move] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)
    elo: dict[chess.Color, int | None] = field(default_factory=dict)

    def board_after(self, plies: int | None = None) -> chess.Board:
        board = chess.Board(self.start_fen)
        for move in self.moves[: len(self.moves) if plies is None else plies]:
            board.push(move)
        return board


def import_fen(fen: str) -> ImportedGame:
    try:
        start = normalize_fen(fen)
    except ValueError as exc:
        raise PgnError(str(exc)) from None
    if chess.Board(start).is_game_over(claim_draw=False):
        raise PgnError("the game is already over in this position")
    return ImportedGame(start_fen=start)


def import_pgn(text: str) -> ImportedGame:
    """Parse the first game of ``text``. Raises ``PgnError`` (with the ply, for a bad move)."""
    if len(text.encode()) > MAX_PGN_BYTES:
        raise PgnError(f"the PGN is larger than {MAX_PGN_BYTES // 1000} KB")
    game = chess.pgn.read_game(io.StringIO(text))
    if game is None:
        raise PgnError("no game found in the PGN")
    variant = game.headers.get("Variant", "Standard")
    if variant.lower() not in ("standard", "chess", "from position"):
        raise PgnError(f"only standard chess is supported, not {variant!r}")

    try:
        board = game.board()
    except ValueError as exc:  # a bad [FEN] header
        raise PgnError(f"the PGN's starting position is invalid: {exc}") from None
    if not board.is_valid():
        raise PgnError("the PGN's starting position is impossible")
    start_fen = board.fen()

    moves = []
    node = game
    while node.variations:
        node = node.variations[0]
        moves.append(node.move)
        if len(moves) > MAX_PLIES:
            raise PgnError(f"the game is longer than {MAX_PLIES} plies")
    if game.errors:
        # python-chess stops at an illegal or unreadable move and records why.
        raise PgnError(
            f"move {len(moves) + 1} of the PGN is illegal or unreadable", ply=len(moves) + 1
        )
    replay = chess.Board(start_fen)
    for ply, move in enumerate(moves, start=1):
        if move not in replay.legal_moves:
            raise PgnError(f"move {ply} of the PGN is illegal", ply=ply)
        replay.push(move)

    headers = {
        name: game.headers[name][:MAX_HEADER_CHARS]
        for name in KEPT_HEADERS
        if game.headers.get(name, "?").strip("?.* ")  # skip the roster's "?" placeholders
    }
    return ImportedGame(
        start_fen=start_fen,
        moves=moves,
        headers=headers,
        elo={
            chess.WHITE: _elo(headers.get("WhiteElo")),
            chess.BLACK: _elo(headers.get("BlackElo")),
        },
    )


def _elo(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        elo = int(value.strip())
    except ValueError:
        return None
    return elo if 100 <= elo <= 3500 else None
