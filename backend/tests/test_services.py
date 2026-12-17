"""EngineBudget: how the move cycle shares its engines."""

import asyncio
import random

from app.services import EngineBudget


async def test_an_urgent_request_goes_before_queued_ones():
    budget = EngineBudget(3)
    order = []
    release = asyncio.Event()

    async def take(name, engines, *, urgent=False, hold=None):
        async with budget.take(engines, urgent=urgent):
            order.append(name)
            if hold is not None:
                await hold.wait()

    holder = asyncio.create_task(take("holder", 3, hold=release))
    await asyncio.sleep(0)
    rating = asyncio.create_task(take("rating", 2))
    await asyncio.sleep(0)
    pick = asyncio.create_task(take("pick", 2, urgent=True))
    await asyncio.sleep(0)
    assert order == ["holder"]  # both wait: the budget is used up

    release.set()
    await asyncio.gather(holder, rating, pick)
    # The rating asked first, but the pick goes first; the two don't fit together.
    assert order == ["holder", "pick", "rating"]


async def test_a_cancelled_urgent_request_holds_nothing_back():
    budget = EngineBudget(1)
    async with budget.take(1):
        pick = asyncio.create_task(budget.take(1, urgent=True).__aenter__())
        await asyncio.sleep(0)
        pick.cancel()
        await asyncio.gather(pick, return_exceptions=True)
    async with asyncio.timeout(1):
        async with budget.take(1):
            assert budget.in_use == 1
    assert budget.in_use == 0


async def test_the_budget_is_never_exceeded():
    budget = EngineBudget(3)
    rng = random.Random(7)
    most = 0

    async def take(engines, urgent):
        nonlocal most
        async with budget.take(engines, urgent=urgent):
            most = max(most, budget.in_use)
            await asyncio.sleep(rng.random() / 1000)

    async with asyncio.timeout(5):
        await asyncio.gather(*(take(rng.choice((1, 2)), rng.random() < 0.3) for _ in range(60)))
    assert most <= budget.size and budget.in_use == 0
