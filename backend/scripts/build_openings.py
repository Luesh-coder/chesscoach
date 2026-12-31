"""Build app/games/openings.tsv from Lichess's chess-openings list (public domain, CC0).

Download a.tsv to e.tsv from https://github.com/lichess-org/chess-openings into a folder, then:

    uv run python scripts/build_openings.py path/to/folder
"""

from __future__ import annotations

import argparse
import csv
import io
from pathlib import Path

import chess.pgn

OUT = Path(__file__).parents[1] / "app" / "games" / "openings.tsv"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()

    named: dict[str, tuple[str, str]] = {}
    for volume in "abcde":
        with (args.folder / f"{volume}.tsv").open(encoding="utf-8", newline="") as file:
            for row in csv.DictReader(file, delimiter="\t"):
                game = chess.pgn.read_game(io.StringIO(row["pgn"]))
                if game is None or game.errors:
                    raise SystemExit(f"unreadable line for {row['name']}: {row['pgn']}")
                named[game.end().board().epd()] = (row["eco"], row["name"])
    lines = (f"{epd}\t{eco}\t{name}\n" for epd, (eco, name) in sorted(named.items()))
    OUT.write_text("".join(lines), encoding="utf-8")
    print(f"{len(named)} openings written to {OUT}")


if __name__ == "__main__":
    main()
