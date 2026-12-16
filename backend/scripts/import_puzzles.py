"""Import (or refresh) the Lichess puzzle dump into Postgres.

    curl -L --create-dirs -o data/lichess_db_puzzle.csv.zst \\
        https://database.lichess.org/lichess_db_puzzle.csv.zst
    uv run alembic upgrade head
    uv run python scripts/import_puzzles.py data/lichess_db_puzzle.csv.zst [--limit N]

Uses DATABASE_URL (default: the docker compose Postgres). Safe to stop and re-run: rows are
upserted in committed batches, and unchanged rows are left alone.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from app.db import create_engine
from app.puzzles.importer import (
    DEFAULT_BATCH_SIZE,
    ImportStats,
    PuzzleRecord,
    import_records,
    open_dump,
    read_records,
)
from app.puzzles.themes import LICHESS_THEMES


def progress(started: float):
    def report(stats: ImportStats) -> None:
        rate = stats.seen / max(time.monotonic() - started, 1e-9)
        print(
            f"{stats.seen:>10,} rows  {stats.inserted:>10,} new  {stats.updated:>10,} updated"
            f"  {rate:>8,.0f} rows/s",
            file=sys.stderr,
        )

    return report


def watch_themes(records: Iterator[PuzzleRecord], unknown: Counter[str]) -> Iterator[PuzzleRecord]:
    """Pass records through, counting themes missing from LICHESS_THEMES."""
    known = set(LICHESS_THEMES)
    for record in records:
        unknown.update(t for t in record.themes if t not in known)
        yield record


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("path", type=Path, help="lichess_db_puzzle.csv.zst (or an unpacked .csv)")
    parser.add_argument("--limit", type=int, help="import only the first N puzzles")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    options = parser.parse_args()
    if not options.path.exists():
        parser.error(f"{options.path} not found")

    engine = create_engine()
    unknown: Counter[str] = Counter()
    started = time.monotonic()
    try:
        with open_dump(options.path) as stream:
            stats = await import_records(
                engine,
                watch_themes(read_records(stream, limit=options.limit), unknown),
                batch_size=options.batch_size,
                on_batch=progress(started),
            )
    finally:
        await engine.dispose()
    print(
        f"done in {time.monotonic() - started:,.0f} s: {stats.seen:,} puzzles, "
        f"{stats.inserted:,} new, {stats.updated:,} updated, {stats.unchanged:,} unchanged"
    )
    if unknown:
        print(f"themes missing from app/puzzles/themes.py: {dict(unknown.most_common())}")


if __name__ == "__main__":
    asyncio.run(main())
