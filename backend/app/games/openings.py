"""Opening names, from Lichess's chess-openings list (public domain, CC0).

``openings.tsv`` holds one named position per line; ``scripts/build_openings.py`` makes it.
Positions are matched, not move orders, so a transposition gets the right name.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import chess

_FILE = Path(__file__).with_name("openings.tsv")


@dataclass(frozen=True)
class Opening:
    eco: str
    name: str
    plies: int  # how far into the game its position came


@cache
def _book() -> dict[str, tuple[str, str]]:
    lines = _FILE.read_text(encoding="utf-8").splitlines()
    rows = (line.split("\t") for line in lines if line)
    return {epd: (eco, name) for epd, eco, name in rows}


def find_opening(boards: Iterable[chess.Board]) -> Opening | None:
    """The last named position among ``boards``: the positions after ply 0, 1, 2, ..."""
    found = None
    for plies, board in enumerate(boards):
        if (named := _book().get(board.epd())) is not None:
            found = Opening(*named, plies)
    return found
