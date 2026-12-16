"""A fake engine for deep-analysis tests: searches answered by position from a script."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

import chess
from chess.engine import Cp, PovScore, Score

# Puzzle KBGVt (CC0): the queen takes a knight with check, and Nd5+ forks king and queen.
KBGVT = "rnb1k2r/1p2nppp/pq6/8/8/2N5/PPP1QPPP/3RKB1R w Kkq - 2 12"
KBGVT_LINE = ["Qxe7+", "Kxe7", "Nd5+", "Ke6", "Nxb6", "Ra7", "Bc4+", "Kf5"]
# Puzzle Z0qLM (CC0): Qxh7+ Kxh7 Rh3#.
Z0QLM = "4r1rk/2p2p1p/2qp1PpQ/6B1/p7/1P1R4/PK5P/8 w - - 0 37"


class ScriptedAnalyser:
    """Answers ``analyse`` from ``script``: ``{fen: [(score, [uci, ...]), ...]}``, best first.

    Scores are relative to the side to move, as an engine reports them. A search restricted to
    root moves gets the scripted line that starts with that move. With ``fallback``, positions
    missing from the script score 0.00 with any legal move.
    """

    def __init__(
        self,
        script: dict[str, list[tuple[Score, list[str]]]],
        delay: float = 0.0,
        fallback: bool = False,
    ):
        self.script = script
        self.delay = delay
        self.fallback = fallback
        self.calls: list[dict] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def analyse(self, board, *, depth, multipv=1, root_moves=None):
        fen = board.fen()
        moves = [m.uci() for m in root_moves] if root_moves is not None else None
        self.calls.append({"fen": fen, "multipv": multipv, "moves": moves, "depth": depth})
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(self.delay)
            if fen not in self.script and self.fallback:
                return [
                    {"score": PovScore(Cp(0), board.turn), "pv": [next(iter(board.legal_moves))]}
                ]
            lines = self.script[fen]
            if moves:
                lines = [line for line in lines if line[1][0] == moves[0]]
            return [
                {
                    "score": PovScore(score, board.turn),
                    "pv": [chess.Move.from_uci(u) for u in pv],
                    "depth": depth,
                }
                for score, pv in lines[:multipv]
            ]
        finally:
            self.in_flight -= 1


def ucis(fen: str, sans: Sequence[str]) -> list[str]:
    board = chess.Board(fen)
    out = []
    for san in sans:
        move = board.parse_san(san)
        out.append(move.uci())
        board.push(move)
    return out


def positions(fen: str, sans: Sequence[str]) -> list[chess.Board]:
    """``fen`` and the position after each move."""
    boards = [chess.Board(fen)]
    for san in sans:
        after = boards[-1].copy(stack=False)
        after.push_san(san)
        boards.append(after)
    return boards


def script_line(
    fen: str,
    sans: Sequence[str],
    white_cp: int,
    *,
    alternative_cp: int = 0,
) -> dict[str, list[tuple[Score, list[str]]]]:
    """Every position along the line scores ``white_cp`` for White, and its best line is the
    rest of the line (any legal move once the line runs out). Positions with White to move also
    get a second line, a quiet move scoring ``alternative_cp``."""
    boards = positions(fen, sans)
    moves = ucis(fen, sans)
    script: dict[str, list[tuple[Score, list[str]]]] = {}
    for i, board in enumerate(boards):
        if board.is_game_over():
            continue
        rest = moves[i:] or [next(iter(board.legal_moves)).uci()]
        sign = 1 if board.turn == chess.WHITE else -1
        lines: list[tuple[Score, list[str]]] = [(Cp(sign * white_cp), rest)]
        if board.turn == chess.WHITE:
            quiet = next(m for m in board.legal_moves if m.uci() != rest[0])
            lines.append((Cp(sign * alternative_cp), [quiet.uci()]))
        script[board.fen()] = lines
    return script
