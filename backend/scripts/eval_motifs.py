"""Measure the motif detectors against Lichess's puzzle tags.

    uv run python scripts/eval_motifs.py [--per-theme 500] [--pool 20000] [--examples 3]

Runs ``detect`` on puzzle solutions, keeping only the solver's motifs, and compares them with
the puzzle's Lichess themes:

- recall: on ``--per-theme`` puzzles tagged with the theme, how often the detector finds it;
- false-positive rate (FPR): on a random ``--pool`` of puzzles, how often it fires on one that
  isn't tagged with the theme;
- precision: of the puzzles where the detector fires, how many are tagged, at the theme's real
  frequency in the bank: p·recall / (p·recall + (1-p)·FPR).

Lichess tags a puzzle's main idea, not every motif in it, so a "false positive" is sometimes a
real but untagged motif: precision here is a lower bound. Check the examples. Themes with
precision >= 0.85 belong in CLAIMABLE_THEMES (app/tools/motifs/__init__.py), and so do themes
below it whose disagreements a hand check finds to be real motifs (HAND_CHECKED_THEMES).
"""

from __future__ import annotations

import argparse
import asyncio
import random
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import func, select

from app.db import create_engine, make_sessionmaker
from app.models import Puzzle
from app.puzzles.bank import (
    MAX_RATING_DEVIATION,
    MIN_PLAYS,
    MIN_POPULARITY,
    puzzle_start,
    sample_puzzles,
)
from app.tools.motifs import CLAIMABLE_THEMES, DETECTED_THEMES, HAND_CHECKED_THEMES, Motif, detect

CLAIMABLE_PRECISION = 0.85
THEME_ORDER = (
    "fork",
    "pin",
    "skewer",
    "discoveredAttack",
    "discoveredCheck",
    "doubleCheck",
    "hangingPiece",
    "sacrifice",
    "mate",
    "mateIn1",
    "mateIn2",
    "mateIn3",
    "mateIn4",
    "mateIn5",
    "backRankMate",
    "smotheredMate",
)
QUALITY = (
    Puzzle.popularity >= MIN_POPULARITY,
    Puzzle.nb_plays >= MIN_PLAYS,
    Puzzle.rating_deviation <= MAX_RATING_DEVIATION,
)


@dataclass
class Scored:
    puzzle: Puzzle
    motifs: list[Motif]  # the solver's

    @property
    def found(self) -> set[str]:
        return {m.theme for m in self.motifs}

    @property
    def tagged(self) -> set[str]:
        return set(self.puzzle.themes)


@dataclass
class ThemeResult:
    theme: str
    prevalence: float
    tagged: list[Scored] = field(default_factory=list)
    untagged: list[Scored] = field(default_factory=list)

    @property
    def misses(self) -> list[Scored]:
        return [s for s in self.tagged if self.theme not in s.found]

    @property
    def false_alarms(self) -> list[Scored]:
        return [s for s in self.untagged if self.theme in s.found]

    @property
    def recall(self) -> float:
        return 1 - len(self.misses) / len(self.tagged) if self.tagged else float("nan")

    @property
    def fpr(self) -> float:
        return len(self.false_alarms) / len(self.untagged) if self.untagged else float("nan")

    @property
    def precision(self) -> float:
        hits = self.prevalence * self.recall
        alarms = (1 - self.prevalence) * self.fpr
        return hits / (hits + alarms) if hits + alarms else float("nan")


def score(puzzles: Sequence[Puzzle]) -> list[Scored]:
    scored = []
    for puzzle in puzzles:
        try:
            start = puzzle_start(puzzle)
        except ValueError:
            continue
        solver = start.board.turn
        motifs = [m for m in detect(start.board, start.solution) if m.by == solver]
        scored.append(Scored(puzzle, motifs))
    return scored


def link(puzzle: Puzzle) -> str:
    return f"https://lichess.org/training/{puzzle.id}"


def show(label: str, examples: Sequence[Scored], theme: str, k: int) -> None:
    for s in examples[:k]:
        start = puzzle_start(s.puzzle)
        said = "; ".join(m.summary for m in s.motifs if m.theme == theme) or "-"
        print(f"    {label} {link(s.puzzle)}  {start.board.fen()}  {' '.join(start.solution_san)}")
        print(f"        lichess: {' '.join(s.puzzle.themes)}")
        print(f"        detector: {said}")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--per-theme", type=int, default=500, help="tagged puzzles per theme")
    parser.add_argument("--pool", type=int, default=20_000, help="random puzzles, for the FPR")
    parser.add_argument("--examples", type=int, default=3, help="disagreements shown per theme")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--themes", nargs="*", default=list(THEME_ORDER))
    options = parser.parse_args()
    unknown = set(options.themes) - DETECTED_THEMES
    if unknown:
        parser.error(f"not detected: {sorted(unknown)}")
    rng = random.Random(options.seed)

    engine = create_engine()
    try:
        async with make_sessionmaker(engine)() as session:
            started = time.monotonic()
            total = await session.scalar(select(func.count()).select_from(Puzzle).where(*QUALITY))
            theme = func.unnest(Puzzle.themes).label("theme")
            counts = Counter(
                dict(
                    (
                        await session.execute(
                            select(theme, func.count()).where(*QUALITY).group_by(theme)
                        )
                    ).all()
                )
            )
            print(
                f"{total:,} puzzles pass the quality filters ({time.monotonic() - started:.1f} s)"
            )

            pivot = rng.random()
            pool = list(
                await session.scalars(
                    select(Puzzle)
                    .where(*QUALITY, Puzzle.random_key >= pivot)
                    .order_by(Puzzle.random_key)
                    .limit(options.pool)
                )
            )
            started = time.monotonic()
            pool_scored = score(pool)
            per_puzzle_ms = 1000 * (time.monotonic() - started) / max(len(pool_scored), 1)
            print(f"detect: {per_puzzle_ms:.2f} ms per puzzle on {len(pool_scored):,} puzzles\n")

            results = []
            for name in options.themes:
                tagged = await sample_puzzles(
                    session,
                    themes=[name],
                    rating_min=0,
                    rating_max=4000,
                    n=options.per_theme,
                    rng=rng,
                )
                results.append(
                    ThemeResult(
                        theme=name,
                        prevalence=counts[name] / total,
                        tagged=score(tagged),
                        untagged=[s for s in pool_scored if name not in s.tagged],
                    )
                )
    finally:
        await engine.dispose()

    header = f"{'theme':<17} {'in bank':>8} {'recall':>7} {'FPR':>7} {'precision':>9}  claimable"
    print(header)
    print("-" * len(header))
    for r in results:
        claimable = (
            "yes"
            if r.precision >= CLAIMABLE_PRECISION
            else "hand-checked"
            if r.theme in HAND_CHECKED_THEMES
            else ""
        )
        print(
            f"{r.theme:<17} {r.prevalence:>8.2%} {r.recall:>7.1%} {r.fpr:>7.2%}"
            f" {r.precision:>9.1%}  {claimable}"
        )
    suggested = sorted(
        r.theme
        for r in results
        if r.precision >= CLAIMABLE_PRECISION or r.theme in HAND_CHECKED_THEMES
    )
    print(f"\nsuggested CLAIMABLE_THEMES: {suggested}")
    print(f"current   CLAIMABLE_THEMES: {sorted(CLAIMABLE_THEMES)}")

    if options.examples:
        print("\nDisagreements (+ detector fired, Lichess didn't tag; - tagged, detector missed):")
        for r in results:
            print(f"  {r.theme}")
            show("+", r.false_alarms, r.theme, options.examples)
            show("-", r.misses, r.theme, options.examples)


if __name__ == "__main__":
    asyncio.run(main())
