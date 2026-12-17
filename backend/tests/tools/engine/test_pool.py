import asyncio
import dataclasses
import os
import signal

import chess
import chess.engine
import pytest

from app.tools.engine.pool import EngineConfig, EnginePool, EngineUnavailableError

# Italian game after 4...Nf6: enough going on that a deep search takes a while.
MIDDLEGAME = "r1bqk2r/pppp1ppp/2n2n2/2b1p3/2B1P3/3P1N2/PPP2PPP/RNBQK2R w KQkq - 1 5"


async def wait_until(predicate, timeout_s=5.0):
    async with asyncio.timeout(timeout_s):
        while not predicate():
            await asyncio.sleep(0.02)


async def wait_for_exit(engine, timeout_s=5.0):
    await asyncio.wait_for(asyncio.shield(engine.protocol.returncode), timeout_s)


def busy_engines(pool):
    idle = set(pool._idle._queue)
    return [e for e in pool._engines if e not in idle]


# Configuration (no engine needed)


def test_config_from_env():
    config = EngineConfig.from_env(
        {
            "STOCKFISH_PATH": "/opt/stockfish",
            "STOCKFISH_POOL_SIZE": "3",
            "STOCKFISH_HASH_MB": "",
            "STOCKFISH_MAX_NODES": "2_000_000",
        }
    )
    assert config == EngineConfig(path="/opt/stockfish", pool_size=3, max_nodes=2_000_000)


def test_config_defaults():
    config = EngineConfig.from_env({})
    assert config == EngineConfig()
    assert 1 <= config.pool_size <= 6


@pytest.mark.parametrize(
    ("env", "message"),
    [({"STOCKFISH_POOL_SIZE": "four"}, "STOCKFISH_POOL_SIZE"), ({"STOCKFISH_HASH_MB": "0"}, "1")],
)
def test_bad_config_is_refused(env, message):
    with pytest.raises(ValueError, match=message):
        EngineConfig.from_env(env)


async def test_missing_binary_is_a_clear_error():
    pool = EnginePool(EngineConfig(path="/nonexistent/stockfish", pool_size=1))
    with pytest.raises(EngineUnavailableError, match="not found"):
        await pool.start()


async def test_binary_that_is_not_an_engine_is_a_clear_error():
    pool = EnginePool(EngineConfig(path="false", pool_size=2))
    with pytest.raises(EngineUnavailableError, match="could not start"):
        await pool.start()
    assert pool.size == 0


async def test_searching_needs_a_running_pool():
    with pytest.raises(RuntimeError, match="not running"):
        await EnginePool(EngineConfig(pool_size=1)).analyse(chess.Board(), depth=8)


# With Stockfish


@pytest.mark.engine
async def test_fingerprint_names_the_engine_and_its_settings(engine_pool):
    fingerprint = engine_pool.fingerprint
    assert fingerprint.startswith("stockfish")
    config = engine_pool.config
    assert fingerprint.endswith(f";hash{config.hash_mb};nodes{config.max_nodes}")
    assert ":" not in fingerprint and " " not in fingerprint  # safe inside a cache key


@pytest.mark.engine
async def test_more_searches_than_engines(engine_pool):
    boards = [chess.Board(MIDDLEGAME) for _ in range(4)]
    results = await asyncio.gather(*(engine_pool.analyse(b, depth=10) for b in boards))
    assert all(len(infos) == 1 and infos[0]["pv"] for infos in results)
    assert engine_pool.idle == engine_pool.size == 2


@pytest.mark.engine
async def test_multipv_and_root_moves(engine_pool):
    board = chess.Board(MIDDLEGAME)
    lines = await engine_pool.analyse(board, depth=10, multipv=3)
    assert len(lines) == 3
    assert len({info["pv"][0] for info in lines}) == 3

    only = chess.Move.from_uci("h2h3")
    [restricted] = await engine_pool.analyse(board, depth=10, root_moves=[only])
    assert restricted["pv"][0] == only


@pytest.mark.engine
async def test_results_are_deterministic(engine_pool):
    # The two searches run on different processes: the queue hands engines out in turn.
    board = chess.Board(MIDDLEGAME)

    def summary(infos):
        return [(str(i["score"].white()), i["pv"], i["depth"]) for i in infos]

    first = await engine_pool.analyse(board, depth=14, multipv=2)
    second = await engine_pool.analyse(board, depth=14, multipv=2)
    assert summary(first) == summary(second)


@pytest.mark.engine
async def test_engine_that_died_while_idle_is_replaced(engine_pool):
    victim = next(iter(engine_pool._engines))
    os.kill(victim.pid, signal.SIGKILL)
    await wait_for_exit(victim)

    results = await asyncio.gather(*(engine_pool.analyse(chess.Board(), depth=8) for _ in range(3)))
    assert all(infos[0]["pv"] for infos in results)
    await wait_until(lambda: engine_pool.size == 2 and engine_pool.idle == 2)
    assert victim not in engine_pool._engines


@pytest.mark.engine
async def test_crash_mid_search_fails_only_that_search(engine_pool):
    search = asyncio.create_task(engine_pool.analyse(chess.Board(MIDDLEGAME), depth=40))
    await wait_until(lambda: engine_pool.idle == 1)
    [busy] = busy_engines(engine_pool)
    os.kill(busy.pid, signal.SIGKILL)

    with pytest.raises(chess.engine.EngineTerminatedError):
        await search
    await wait_until(lambda: engine_pool.size == 2 and engine_pool.idle == 2)
    assert (await engine_pool.analyse(chess.Board(), depth=8))[0]["pv"]


@pytest.mark.engine
async def test_cancelled_search_replaces_its_engine(engine_pool):
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.2):
            await engine_pool.analyse(chess.Board(MIDDLEGAME), depth=40)

    await wait_until(lambda: engine_pool.size == 2 and engine_pool.idle == 2)
    assert (await engine_pool.analyse(chess.Board(), depth=8))[0]["pv"]


@pytest.mark.engine
async def test_close_stops_every_engine():
    pool = EnginePool(dataclasses.replace(EngineConfig.from_env(), pool_size=2))
    await pool.start()
    engines = list(pool._engines)
    await pool.close()

    for engine in engines:
        await wait_for_exit(engine)
    assert pool.size == 0
    with pytest.raises(RuntimeError, match="not running"):
        await pool.analyse(chess.Board(), depth=8)
