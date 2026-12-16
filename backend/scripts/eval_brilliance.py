"""Measure the brilliant-move label and deep_analysis on Lichess puzzles.

    uv run python scripts/eval_brilliance.py [--n 100] [--deep 30] [--seed 1] [--examples 5]

Judges three sets of moves with ``judge_move`` (the searches behind evaluate_move):

- sacrifices: the solver's first move in puzzles tagged ``sacrifice``, when that move is itself
  a sacrifice by ``features.find_sacrifice``. Most should be rated brilliant; the rest show
  which condition stopped them (already winning, worse afterwards, not best);
- setup moves: each puzzle's first move, the opponent's mistake that allows the tactic. A
  negative control: these should almost never be brilliant;
- untagged: the solver's first move in puzzles not tagged ``sacrifice``: how often the label
  fires outside the sacrifices Lichess names.

Also times judge_move (multipv 2, as evaluate_move now runs it) against the previous pair of
searches (multipv 1), and runs deep_analysis on up to --deep moves rated brilliant: latency,
lines spliced, extended or cut short, payoff kinds and line length. Needs Postgres with the
puzzle bank and Stockfish.
"""

from __future__ import annotations

import argparse
import asyncio
import random
import statistics
import time
from collections import Counter
from dataclasses import dataclass

import chess
from sqlalchemy import select

from app.db import create_engine, make_sessionmaker
from app.models import Puzzle
from app.puzzles.bank import (
    MAX_RATING_DEVIATION,
    MIN_PLAYS,
    MIN_POPULARITY,
    puzzle_start,
    sample_puzzles,
)
from app.tools.context import TurnContext
from app.tools.engine.judge import JUDGE_DEPTH, Judgement, judge_move
from app.tools.engine.pool import EnginePool
from app.tools.features import find_sacrifice
from app.tools.registry import registry
from app.tools.runtime import start_tools, stop_tools

QUALITY = (
    Puzzle.popularity >= MIN_POPULARITY,
    Puzzle.nb_plays >= MIN_PLAYS,
    Puzzle.rating_deviation <= MAX_RATING_DEVIATION,
)


@dataclass
class Case:
    puzzle: Puzzle
    board: chess.Board
    move: chess.Move
    judgement: Judgement | None = None
    seconds: float = 0.0  # judge_move
    old_seconds: float = 0.0  # the previous searches: multipv 1 and the played move

    @property
    def link(self) -> str:
        return f"https://lichess.org/training/{self.puzzle.id}"

    @property
    def brilliant(self) -> bool:
        return self.judgement is not None and self.judgement.classification == "brilliant"


def solver_case(puzzle: Puzzle) -> Case | None:
    try:
        start = puzzle_start(puzzle)
    except ValueError:
        return None
    return Case(puzzle, start.board, start.solution[0])


def setup_case(puzzle: Puzzle) -> Case:
    board = chess.Board(puzzle.fen)
    return Case(puzzle, board, chess.Move.from_uci(puzzle.moves[0]))


async def judge_all(pool: EnginePool, cases: list[Case]) -> None:
    # Each judgement runs two searches at once; keep every search on its own engine.
    gate = asyncio.Semaphore(max(1, pool.config.pool_size // 2))

    async def one(case: Case) -> None:
        async with gate:
            started = time.perf_counter()
            case.judgement = await judge_move(pool, case.board, case.move)
            case.seconds = time.perf_counter() - started
            started = time.perf_counter()
            await asyncio.gather(
                pool.analyse(case.board, depth=JUDGE_DEPTH),
                pool.analyse(case.board, depth=JUDGE_DEPTH, root_moves=[case.move]),
            )
            case.old_seconds = time.perf_counter() - started

    await asyncio.gather(*(one(c) for c in cases))


def pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:5.1f}%" if whole else "    -"


def quantiles(values: list[float]) -> tuple[float, float, float]:
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]
    return statistics.median(ordered), p95, ordered[-1]


def why_not(j: Judgement) -> tuple[str, str]:
    """Which brilliance condition a move missed: a short reason and the detail."""
    if j.sacrifice is None:
        return "no sacrifice", "the engine's line gives nothing up"
    if j.classification in ("inaccuracy", "mistake", "blunder"):
        return "unsound", f"{j.classification}, drop {j.drop}"
    if j.alternative is not None and j.alternative.mover_win_pct >= 90:
        return "already winning", f"the next best scores {j.alternative.mover_win_pct}"
    if j.mover_win_pct_after < 50:
        return "worse afterwards", f"{j.mover_win_pct_after}"
    if j.drop >= 2:
        return "not best", f"drop {j.drop}"
    return j.classification, ""


def describe(case: Case) -> str:
    j = case.judgement
    assert j is not None
    alt = j.alternative.mover_win_pct if j.alternative else None
    sac = f"{j.sacrifice.points} pts" if j.sacrifice else "none"
    return (
        f"{case.link}  {case.board.fen()}  {case.board.san(case.move)}: {j.classification}, "
        f"after {j.mover_win_pct_after}, next best {alt}, sacrifice {sac}"
    )


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--n", type=int, default=100, help="moves per set")
    parser.add_argument("--deep", type=int, default=30, help="deep analyses of brilliant moves")
    parser.add_argument("--rating", type=int, nargs=2, default=(1000, 2400))
    parser.add_argument("--examples", type=int, default=5)
    parser.add_argument("--seed", type=int, default=1)
    options = parser.parse_args()
    rng = random.Random(options.seed)
    low, high = options.rating

    db = create_engine()
    try:
        async with make_sessionmaker(db)() as session:
            tagged = await sample_puzzles(
                session,
                themes=["sacrifice"],
                rating_min=low,
                rating_max=high,
                n=options.n * 3,
                rng=rng,
            )
            untagged = list(
                await session.scalars(
                    select(Puzzle)
                    .where(
                        *QUALITY,
                        Puzzle.rating.between(low, high),
                        ~Puzzle.themes.contains(["sacrifice"]),
                        Puzzle.random_key >= rng.random() * 0.9,
                    )
                    .order_by(Puzzle.random_key)
                    .limit(options.n)
                )
            )
    finally:
        await db.dispose()

    sacrifices = []
    for puzzle in tagged:
        case = solver_case(puzzle)
        if case is None:
            continue
        start = puzzle_start(puzzle)
        if find_sacrifice(start.board, start.solution[:3]) is not None:
            sacrifices.append(case)
    sacrifices = sacrifices[: options.n]
    plain = [c for c in map(solver_case, untagged) if c is not None]
    setups = [setup_case(p) for p in (tagged[: options.n // 2] + untagged[: options.n // 2])]
    sets = {"sacrifices": sacrifices, "setup moves": setups, "untagged": plain}

    pool = await start_tools()
    try:
        started = time.perf_counter()
        await judge_all(pool, [c for cases in sets.values() for c in cases])
        print(
            f"judged {sum(map(len, sets.values()))} moves in {time.perf_counter() - started:.0f} s"
        )
        print(f"engine: {pool.fingerprint}, {pool.config.pool_size} engines\n")

        print(f"{'set':<13} {'moves':>5}  {'brilliant':>9}  {'best/good':>9}  {'bad':>6}")
        for name, cases in sets.items():
            labels = Counter(c.judgement.classification for c in cases if c.judgement)
            bad = labels["inaccuracy"] + labels["mistake"] + labels["blunder"]
            print(
                f"{name:<13} {len(cases):>5}  {pct(labels['brilliant'], len(cases)):>9}  "
                f"{pct(labels['best'] + labels['good'], len(cases)):>9}  {pct(bad, len(cases)):>6}"
            )

        everything = [c for cases in sets.values() for c in cases]
        new = quantiles([c.seconds for c in everything])
        old = quantiles([c.old_seconds for c in everything])
        print(
            f"\njudge_move (multipv 2): p50 {new[0]:.2f} s, p95 {new[1]:.2f} s, max {new[2]:.2f} s"
        )
        print(f"before (multipv 1):     p50 {old[0]:.2f} s, p95 {old[1]:.2f} s, max {old[2]:.2f} s")

        reasons = Counter(
            why_not(c.judgement)[0] for c in sacrifices if c.judgement and not c.brilliant
        )
        if reasons:
            missed = ", ".join(f"{k} {v}" for k, v in reasons.most_common())
            print(f"\nsacrifices not rated brilliant: {missed}")

        brilliant = [c for c in everything if c.brilliant][: options.deep]
        if brilliant:
            await deep_report(brilliant)

        print("\nExamples")
        for label, cases in (
            ("- sacrifice, not brilliant", [c for c in sacrifices if not c.brilliant]),
            ("+ setup move rated brilliant", [c for c in setups if c.brilliant]),
            ("+ untagged, rated brilliant", [c for c in plain if c.brilliant]),
            ("= sacrifice rated brilliant", [c for c in sacrifices if c.brilliant]),
        ):
            for case in cases[: options.examples]:
                assert case.judgement is not None
                print(f"  {label}: {describe(case)}")
                if not case.brilliant:
                    reason, detail = why_not(case.judgement)
                    print(f"      why not: {reason} ({detail})")
    finally:
        await stop_tools()


async def deep_report(cases: list[Case]) -> None:
    seconds, plies, payoffs = [], [], Counter()
    spliced = extended = truncated = errors = 0
    for case in cases:
        args = {"fen": case.board.fen(), "move": case.move.uci()}
        started = time.perf_counter()
        result = await registry.call("deep_analysis", args, TurnContext())
        seconds.append(time.perf_counter() - started)
        if not result.ok:
            errors += 1
            print(f"  deep_analysis failed on {case.link}: {result.error}")
            continue
        out = result.output
        plies.append(len(out["line"]))
        payoffs[out["payoff"]["kind"] if out["payoff"] else "none (long-term)"] += 1
        spliced += out["spliced"] > 0
        extended += out["extended"] > 0
        truncated += out["truncated"]
    p50, p95, worst = quantiles(seconds)
    n = len(cases)
    print(f"\ndeep_analysis on {n} brilliant moves (cold, no cache):")
    print(f"  latency p50 {p50:.1f} s, p95 {p95:.1f} s, max {worst:.1f} s; errors {errors}")
    if plies:
        print(f"  line length: median {statistics.median(plies)} plies, max {max(plies)}")
    print(
        f"  lines spliced {pct(spliced, n).strip()}, extended {pct(extended, n).strip()}, "
        f"cut short {pct(truncated, n).strip()}"
    )
    print("  payoffs: " + ", ".join(f"{k} {v}" for k, v in payoffs.most_common()))


if __name__ == "__main__":
    asyncio.run(main())
