import io
from dataclasses import replace
from pathlib import Path

import pytest
import zstandard
from sqlalchemy import text

from app.puzzles.importer import ImportStats, import_records, open_dump, read_records

SAMPLE = Path(__file__).parents[1] / "fixtures" / "puzzles_sample.csv"


def sample_records():
    with open_dump(SAMPLE) as stream:
        return list(read_records(stream))


# Parsing (no database)


def test_reads_the_lichess_format():
    records = sample_records()
    assert [r.id for r in records] == ["t0001", "t0002", "t0003", "t0004"]
    first = records[0]
    assert first.fen == "5k2/5ppp/8/8/8/8/5PPP/R5K1 b - - 0 1"
    assert first.moves == ("f8g8", "a1a8")
    assert (first.rating, first.rating_deviation, first.popularity, first.nb_plays) == (
        650,
        76,
        95,
        4210,
    )
    assert first.themes == ("backRankMate", "endgame", "mate", "mateIn1", "oneMove")
    assert first.opening_tags == ()
    assert first.game_url == "https://lichess.org/abcdefgh#61"
    assert records[3].opening_tags == ("Kings_Pawn_Game", "Kings_Pawn_Game_Other_variations")


def test_reads_a_zstd_dump(tmp_path):
    dump = tmp_path / "lichess_db_puzzle.csv.zst"
    dump.write_bytes(zstandard.ZstdCompressor().compress(SAMPLE.read_bytes()))
    with open_dump(dump) as stream:
        assert [r.id for r in read_records(stream, limit=2)] == ["t0001", "t0002"]


def test_refuses_a_file_that_is_not_the_puzzle_dump():
    with pytest.raises(ValueError, match="missing columns"):
        list(read_records(io.StringIO("Event,Site\nx,y\n")))


def test_bad_rows_name_their_line():
    header = SAMPLE.read_text().splitlines()[0]
    bad = io.StringIO(f"{header}\nzz,8/8/8/8/8/8/8/8 w - - 0 1,e2e4 e7e5,high,1,1,1,fork,,,\n")
    with pytest.raises(ValueError, match="line 2"):
        list(read_records(bad))


# Importing (Postgres)


async def count(engine) -> int:
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT count(*) FROM puzzles"))).scalar_one()


@pytest.mark.db
async def test_import_inserts_then_leaves_unchanged_rows_alone(db_engine):
    batches = []
    first = await import_records(db_engine, sample_records(), batch_size=3, on_batch=batches.append)
    assert (first.seen, first.inserted, first.updated) == (4, 4, 0)
    assert len(batches) == 2
    assert await count(db_engine) == 4

    again = await import_records(db_engine, sample_records())
    assert (again.inserted, again.updated, again.unchanged) == (0, 0, 4)


@pytest.mark.db
async def test_reimport_updates_changed_ratings(db_engine):
    await import_records(db_engine, sample_records())
    changed = [replace(r, rating=1234) if r.id == "t0002" else r for r in sample_records()]
    stats = await import_records(db_engine, changed)
    assert stats == ImportStats(seen=4, inserted=0, updated=1)

    async with db_engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT rating, themes, random_key FROM puzzles WHERE id = 't0002'")
            )
        ).one()
    assert row.rating == 1234
    assert row.themes == ["crushing", "endgame", "fork", "short"]
    assert 0 <= row.random_key < 1
