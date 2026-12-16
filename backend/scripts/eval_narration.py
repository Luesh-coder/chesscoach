"""Narrate every brilliant fixture at every level with real Claude, and measure the result.

For each move in tests/fixtures/brilliant.yaml rated brilliant (7) and each level (3), runs
deep_analysis with Stockfish, asks Claude for the narration and puts it through the claim
checker, exactly as a click on "Deep analysis" does, without the cache. Reports how often the
first draft passed, needed its repair or fell back to templates; which checker rules failed;
latency p50/p95; and cost. Writes every narration to --out to read side by side.

This calls the Claude API and costs money (about $1 for the full run on Opus 5.5): it stops
after printing the plan unless you pass --yes. --fake runs the whole pipeline with the fake
LLM instead, for free.

    uv run python scripts/eval_narration.py                # print the plan and the estimate
    uv run python scripts/eval_narration.py --yes          # run it
    uv run python scripts/eval_narration.py --fake         # check the script itself
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

from app.coach.deep import Narrator, Walkthrough, walkthrough_for
from app.coach.levels import Band, Level
from app.coach.llm import LLM, AnthropicLLM, FakeLLM, LLMRequest, LLMResponse
from app.coach.quota import MemoryTurnQuota
from app.db import get_sessionmaker
from app.services import Services
from app.settings import Settings
from app.tools.cache import InMemoryToolCache
from app.tools.context import TurnContext
from app.tools.runtime import start_tools, stop_tools

BACKEND = Path(__file__).resolve().parents[1]
FIXTURES = BACKEND / "tests" / "fixtures" / "brilliant.yaml"
LEVELS: dict[Band, int] = {"beginner": 800, "intermediate": 1400, "advanced": 2000}
EST_COST_USD = 0.05  # per narration on Opus 5.5, from the plan's estimate


class Recording:
    """Keeps every response, to count tokens and cost per narration."""

    def __init__(self, inner: LLM) -> None:
        self.inner = inner
        self.responses: list[LLMResponse] = []

    def model_for(self, route: str) -> str:
        return self.inner.model_for(route)

    async def complete(self, request: LLMRequest) -> LLMResponse:
        response = await self.inner.complete(request)
        self.responses.append(response)
        return response

    async def close(self) -> None:
        return None


def brilliant_cases(only: list[str] | None) -> list[dict[str, Any]]:
    cases = [
        case
        for case in yaml.safe_load(FIXTURES.read_text())
        if "brilliant" in case["expect"].get("classification", [])
    ]
    return [c for c in cases if not only or any(o in c["id"] for o in only)]


async def build(case: dict[str, Any], band: Band) -> Walkthrough:
    ctx = TurnContext.start(max_tool_calls=1)
    level = Level(rating=LEVELS[band], band=band)
    return await walkthrough_for(case["fen"], case["move"], "user", 1, level, ctx)


async def narrate_one(
    services: Services, llm: LLM, case: dict[str, Any], walk: Walkthrough
) -> dict[str, Any]:
    recording = Recording(llm)
    job = Services(
        settings=services.settings,
        sessionmaker=services.sessionmaker,
        llm=recording,
        quota=services.quota,
    )
    started = time.perf_counter()
    narration = await Narrator(job, None, None, use_cache=False).narrate(walk)
    seconds = time.perf_counter() - started
    cost = sum(r.usage.cost_usd(r.model) for r in recording.responses)
    rules = Counter(
        p["code"]
        for name, found in narration.problems.items()
        if name != "after_repair"
        for p in found
    )
    return {
        "case": case["id"],
        "band": walk.level.band,
        "status": narration.check_status,
        "source": narration.source,
        "reason": narration.reason,
        "requests": len(recording.responses),
        "seconds": round(seconds, 1),
        "cost_usd": round(cost, 4),
        "rules": dict(rules),
        "headline": narration.headline,
        "steps": [
            {"ply": s.ply, "text": narration.steps.get(s.ply), "template": s.template}
            for s in walk.steps
        ],
        "takeaway": narration.takeaway,
        "problems": narration.problems,
    }


def percentile(values: list[float], q: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cases", nargs="*", help="only fixture ids containing these")
    parser.add_argument("--levels", nargs="*", choices=list(LEVELS), default=list(LEVELS))
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--out", type=Path, default=BACKEND / "data" / "eval_narration.json")
    parser.add_argument("--yes", action="store_true", help="call the Claude API (costs money)")
    parser.add_argument("--fake", action="store_true", help="use the fake LLM (free)")
    args = parser.parse_args()

    cases = brilliant_cases(args.cases)
    jobs = [(case, band) for case in cases for band in args.levels]
    settings = Settings.from_env()
    model = settings.model_for("narration")
    print(f"{len(cases)} moves x {len(args.levels)} levels = {len(jobs)} narrations with {model}")
    if not args.fake and not args.yes:
        print(f"Estimated cost: about ${len(jobs) * EST_COST_USD:.2f}. Pass --yes to run.")
        return

    llm: LLM = FakeLLM() if args.fake else AnthropicLLM(settings)
    await start_tools(cache=InMemoryToolCache())
    services = Services(
        settings=settings,
        sessionmaker=get_sessionmaker(),
        llm=llm,
        quota=MemoryTurnQuota(limit=10_000),
    )
    limit = asyncio.Semaphore(args.concurrency)

    async def run(case: dict[str, Any], walk: Walkthrough) -> dict[str, Any]:
        async with limit:
            result = await narrate_one(services, llm, case, walk)
            print(
                f"  {result['case'][:40]:40} {result['band']:12} {result['status']:9} "
                f"{result['seconds']:5.1f}s ${result['cost_usd']:.4f} {result['rules'] or ''}"
            )
            return result

    try:
        # One analysis at a time (each uses all but one engine); the levels of a move share it
        # through the tool cache. Then the narrations, concurrently.
        walks = [(case, await build(case, band)) for case, band in jobs]
        print(f"analysed {len(cases)} moves; narrating")
        results = await asyncio.gather(*(run(case, walk) for case, walk in walks))
    finally:
        await stop_tools()
        await llm.close()

    statuses = Counter(r["status"] for r in results)
    rules: Counter[str] = Counter()
    for r in results:
        rules.update(r["rules"])
    seconds = [r["seconds"] for r in results]
    costs = [r["cost_usd"] for r in results]
    print()
    print("check status:", ", ".join(f"{k} {v}/{len(results)}" for k, v in statuses.most_common()))
    print("failed rules (first drafts):", dict(rules.most_common()) or "none")
    print(f"latency: p50 {percentile(seconds, 0.5):.1f}s, p95 {percentile(seconds, 0.95):.1f}s")
    print(f"cost: ${sum(costs):.3f} total, ${statistics.fmean(costs):.4f} per narration")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=2))
    print(f"narrations written to {args.out}")


if __name__ == "__main__":
    asyncio.run(main())
