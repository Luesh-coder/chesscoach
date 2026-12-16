"""Load the Lichess puzzle dump into the ``puzzles`` table.

The dump (https://database.lichess.org/#puzzles, CC0) is a zstd-compressed CSV of about 6.2M
puzzles. Rows are streamed, never held in memory all at once, and written in batches: each batch
is COPYed into a temporary table, then upserted into ``puzzles`` and committed. So an import
can be stopped and re-run, and re-running it with a newer dump only updates ratings, play
counts and tags. ``fen`` and ``moves`` never change for a puzzle id.
"""

from __future__ import annotations

import csv
import io
import itertools
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import astuple, dataclass
from pathlib import Path
from typing import TextIO

import zstandard
from sqlalchemy.ext.asyncio import AsyncEngine

REQUIRED_COLUMNS = frozenset(
    {"PuzzleId", "FEN", "Moves", "Rating", "RatingDeviation", "Popularity", "NbPlays", "Themes"}
)
COLUMNS = (
    "id",
    "fen",
    "moves",
    "rating",
    "rating_deviation",
    "popularity",
    "nb_plays",
    "themes",
    "opening_tags",
    "game_url",
)
UPDATABLE = COLUMNS[3:]  # everything but id, fen and moves
DEFAULT_BATCH_SIZE = 50_000

_UPSERT = f"""
WITH upserted AS (
    INSERT INTO puzzles ({", ".join(COLUMNS)})
    SELECT {", ".join(COLUMNS)} FROM puzzles_stage
    ON CONFLICT (id) DO UPDATE SET
        {", ".join(f"{c} = EXCLUDED.{c}" for c in UPDATABLE)}, updated_at = now()
    WHERE ({", ".join(f"puzzles.{c}" for c in UPDATABLE)})
        IS DISTINCT FROM ({", ".join(f"EXCLUDED.{c}" for c in UPDATABLE)})
    RETURNING (xmax = 0) AS inserted
)
SELECT count(*) FILTER (WHERE inserted) AS inserted,
       count(*) FILTER (WHERE NOT inserted) AS updated
FROM upserted
"""


@dataclass(frozen=True, slots=True)
class PuzzleRecord:
    id: str
    fen: str
    moves: tuple[str, ...]
    rating: int
    rating_deviation: int
    popularity: int
    nb_plays: int
    themes: tuple[str, ...]
    opening_tags: tuple[str, ...]
    game_url: str | None

    def as_row(self) -> tuple:
        return astuple(self)


@dataclass
class ImportStats:
    seen: int = 0
    inserted: int = 0
    updated: int = 0

    @property
    def unchanged(self) -> int:
        return self.seen - self.inserted - self.updated


def open_dump(path: Path) -> TextIO:
    """Open the dump for reading as text, decompressing a ``.zst`` file as it streams."""
    if path.suffix == ".zst":
        compressed = path.open("rb")
        reader = zstandard.ZstdDecompressor().stream_reader(compressed, closefd=True)
        return io.TextIOWrapper(reader, encoding="utf-8", newline="")
    return path.open(encoding="utf-8", newline="")


def parse_record(row: Mapping[str, str | None]) -> PuzzleRecord:
    def field(name: str) -> str:
        return (row.get(name) or "").strip()

    return PuzzleRecord(
        id=field("PuzzleId"),
        fen=field("FEN"),
        moves=tuple(field("Moves").split()),
        rating=int(field("Rating")),
        rating_deviation=int(field("RatingDeviation")),
        popularity=int(field("Popularity")),
        nb_plays=int(field("NbPlays")),
        themes=tuple(field("Themes").split()),
        opening_tags=tuple(field("OpeningTags").split()),
        game_url=field("GameUrl") or None,
    )


def read_records(stream: TextIO, *, limit: int | None = None) -> Iterator[PuzzleRecord]:
    """Parse the CSV. Columns the table doesn't store (such as ``DailyDate``) are ignored."""
    reader = csv.DictReader(stream)
    missing = REQUIRED_COLUMNS - set(reader.fieldnames or ())
    if missing:
        raise ValueError(f"not a Lichess puzzle CSV: missing columns {sorted(missing)}")
    for row in itertools.islice(reader, limit):
        try:
            record = parse_record(row)
        except ValueError as exc:
            raise ValueError(f"line {reader.line_num}: {exc}") from None
        if not record.id or len(record.moves) < 2:
            raise ValueError(f"line {reader.line_num}: a puzzle needs an id and at least 2 moves")
        yield record


async def import_records(
    engine: AsyncEngine,
    records: Iterable[PuzzleRecord],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    on_batch: Callable[[ImportStats], None] | None = None,
) -> ImportStats:
    stats = ImportStats()
    for batch in itertools.batched(records, batch_size):
        inserted, updated = await _upsert_batch(engine, batch)
        stats.seen += len(batch)
        stats.inserted += inserted
        stats.updated += updated
        if on_batch is not None:
            on_batch(stats)
    return stats


async def _upsert_batch(engine: AsyncEngine, batch: tuple[PuzzleRecord, ...]) -> tuple[int, int]:
    async with engine.connect() as conn:
        # COPY needs asyncpg itself; its own transaction keeps the temp table for the batch.
        raw = await conn.get_raw_connection()
        driver = raw.driver_connection
        assert driver is not None
        async with driver.transaction():
            await driver.execute(
                "CREATE TEMP TABLE puzzles_stage (LIKE puzzles INCLUDING DEFAULTS) ON COMMIT DROP"
            )
            await driver.copy_records_to_table(
                "puzzles_stage", records=[r.as_row() for r in batch], columns=COLUMNS
            )
            row = await driver.fetchrow(_UPSERT)
    return row["inserted"], row["updated"]
