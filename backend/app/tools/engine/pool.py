"""A pool of Stockfish processes, shared by the engine tools and, later, the analysis worker.

Design:

* **One search per process, one thread per process.** Each engine runs ``Threads=1``; the pool
  scales by running more processes. Idle engines wait in a queue, and a search holds one engine.
* **Deterministic results.** Every search starts with ``ucinewgame`` (python-chess sends it when
  ``game`` is a new object), which clears the hash, and stops at a depth or a node count, never
  at a time limit. With one thread, the same position and limits give the same answer on any
  machine under any load, which is what makes caching engine results by position safe.
  ``fingerprint`` names everything else that changes results, for the cache namespace.
* **Replace, don't repair.** An engine goes back in the queue only after a clean search. Any
  exception during a search (a crash, a cancelled timeout, a protocol error) kills that process,
  and a replacement starts in the background.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import os
import re
import shutil
from collections.abc import AsyncIterator, Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol

import chess
import chess.engine

logger = logging.getLogger(__name__)

DEFAULT_HASH_MB = 64
# Caps the worst case. Measured with Stockfish 19 on one Apple Silicon core: middlegames search
# ~450-530k nodes/s, so 1.5M nodes is about 3 s. Default calls stay under it (depth 18 is
# 0.5-1M nodes at multipv 3, under 0.35M at multipv 1); deep multipv-5 searches stop early and
# report the depth they reached. Re-run `scripts/engine_demo.py --bench` on the deploy machine,
# since server cores are often slower. Changing it changes results: it is in the fingerprint.
DEFAULT_MAX_NODES = 1_500_000
SPAWN_TIMEOUT_S = 10.0
QUIT_TIMEOUT_S = 2.0
RESPAWN_MAX_DELAY_S = 30.0
INFO = chess.engine.INFO_BASIC | chess.engine.INFO_SCORE | chess.engine.INFO_PV


def _default_pool_size() -> int:
    # Half the cores, up to 6: with one engine kept back (see app.main), the move cycle can then
    # pick the coach's reply and rate both moves of a turn at once (1 + 2 + 2 engines).
    return max(1, min(6, (os.cpu_count() or 2) // 2))


class EngineUnavailableError(RuntimeError):
    """Stockfish can't be found or won't start."""


@dataclass(frozen=True)
class EngineConfig:
    path: str = "stockfish"
    pool_size: int = dataclasses.field(default_factory=_default_pool_size)
    hash_mb: int = DEFAULT_HASH_MB
    max_nodes: int = DEFAULT_MAX_NODES

    def __post_init__(self) -> None:
        for name in ("pool_size", "hash_mb", "max_nodes"):
            if getattr(self, name) < 1:
                raise ValueError(f"EngineConfig.{name} must be at least 1")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> EngineConfig:
        """Read ``STOCKFISH_PATH``, ``STOCKFISH_POOL_SIZE``, ``STOCKFISH_HASH_MB`` and
        ``STOCKFISH_MAX_NODES``; unset or empty values keep the defaults."""
        env = os.environ if environ is None else environ
        values: dict[str, str | int] = {}
        if path := env.get("STOCKFISH_PATH", "").strip():
            values["path"] = path
        for field_name, var in (
            ("pool_size", "STOCKFISH_POOL_SIZE"),
            ("hash_mb", "STOCKFISH_HASH_MB"),
            ("max_nodes", "STOCKFISH_MAX_NODES"),
        ):
            raw = env.get(var, "").strip().replace("_", "")
            if raw:
                try:
                    values[field_name] = int(raw)
                except ValueError:
                    raise ValueError(f"{var} must be an integer, got {raw!r}") from None
        return cls(**values)  # type: ignore[arg-type]


class Analyser(Protocol):
    """What the tools need from a pool; tests substitute a fake."""

    async def analyse(
        self,
        board: chess.Board,
        *,
        depth: int,
        multipv: int = 1,
        root_moves: Iterable[chess.Move] | None = None,
    ) -> list[chess.engine.InfoDict]: ...


@dataclass(eq=False)
class _Engine:
    transport: asyncio.SubprocessTransport
    protocol: chess.engine.UciProtocol

    @property
    def alive(self) -> bool:
        return not self.protocol.returncode.done()

    @property
    def pid(self) -> int:
        return self.transport.get_pid()


class EnginePool:
    def __init__(self, config: EngineConfig | None = None) -> None:
        self.config = config or EngineConfig()
        self._idle: asyncio.Queue[_Engine] = asyncio.Queue()
        self._engines: set[_Engine] = set()  # every live engine, idle or busy
        self._respawns: set[asyncio.Task[None]] = set()
        self._path: str | None = None
        self._engine_name: str | None = None
        self._started = False
        self._closed = False

    # Lifecycle

    async def start(self) -> None:
        """Start ``pool_size`` engines. Raises ``EngineUnavailableError`` if any won't start."""
        if self._started:
            raise RuntimeError("engine pool already started")
        self._started = True
        path = shutil.which(self.config.path)
        if path is None:
            raise EngineUnavailableError(
                f"Stockfish not found at {self.config.path!r}: install it "
                "(macOS: brew install stockfish) or set STOCKFISH_PATH"
            )
        self._path = path
        results = await asyncio.gather(
            *(self._spawn() for _ in range(self.config.pool_size)), return_exceptions=True
        )
        engines = [r for r in results if isinstance(r, _Engine)]
        failures = [r for r in results if not isinstance(r, _Engine)]
        if failures:
            for engine in engines:
                engine.transport.close()
            raise failures[0]
        for engine in engines:
            self._add(engine)
        logger.info(
            "started %d x %s (hash %d MB, max %d nodes)",
            len(engines),
            self._engine_name,
            self.config.hash_mb,
            self.config.max_nodes,
        )

    async def close(self) -> None:
        """Stop every engine, including any being restarted. Searches in flight fail."""
        self._closed = True
        for task in self._respawns:
            task.cancel()
        await asyncio.gather(*self._respawns, return_exceptions=True)
        engines = list(self._engines)
        self._engines.clear()
        while not self._idle.empty():
            self._idle.get_nowait()
        await asyncio.gather(*(self._quit(engine) for engine in engines))

    async def __aenter__(self) -> EnginePool:
        await self.start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    # Status

    @property
    def engine_name(self) -> str:
        if self._engine_name is None:
            raise RuntimeError("engine pool not started")
        return self._engine_name

    @property
    def fingerprint(self) -> str:
        """Everything about the engine setup that changes results, for cache namespaces."""
        name = re.sub(r"[^A-Za-z0-9.]+", "-", self.engine_name).strip("-").lower()
        return f"{name};hash{self.config.hash_mb};nodes{self.config.max_nodes}"

    @property
    def size(self) -> int:
        """Live engines, idle or busy. Below ``pool_size`` while replacements start."""
        return len(self._engines)

    @property
    def idle(self) -> int:
        return self._idle.qsize()

    # Searching

    async def analyse(
        self,
        board: chess.Board,
        *,
        depth: int,
        multipv: int = 1,
        root_moves: Iterable[chess.Move] | None = None,
    ) -> list[chess.engine.InfoDict]:
        """Search ``board`` to ``depth`` (capped at ``max_nodes``) and return the best lines.

        ``root_moves`` restricts the search to those moves (UCI ``searchmoves``). The caller
        must pass a legal position with at least one legal move. Waits for a free engine.
        """
        limit = chess.engine.Limit(depth=depth, nodes=self.config.max_nodes)
        moves = list(root_moves) if root_moves is not None else None
        async with self._acquire() as engine:
            return await engine.protocol.analyse(
                board, limit, multipv=multipv, root_moves=moves, game=object(), info=INFO
            )

    @contextlib.asynccontextmanager
    async def _acquire(self) -> AsyncIterator[_Engine]:
        if not self._started or self._closed:
            raise RuntimeError("engine pool is not running")
        while True:
            engine = await self._idle.get()
            if engine.alive:
                break
            logger.warning("Stockfish process %d died while idle; replacing it", engine.pid)
            self._replace(engine)
        clean = False
        try:
            yield engine
            clean = True
        finally:
            if clean and not self._closed:
                self._idle.put_nowait(engine)
            else:
                self._replace(engine)

    # Engines

    async def _spawn(self) -> _Engine:
        assert self._path is not None
        try:
            async with asyncio.timeout(SPAWN_TIMEOUT_S):
                transport, protocol = await chess.engine.popen_uci(self._path)
        except (OSError, TimeoutError, chess.engine.EngineError) as exc:
            raise EngineUnavailableError(
                f"could not start Stockfish at {self._path}: {exc}"
            ) from exc
        engine = _Engine(transport, protocol)
        try:
            await protocol.configure({"Threads": 1, "Hash": self.config.hash_mb})
        except BaseException:
            transport.close()
            raise
        if self._engine_name is None:
            self._engine_name = protocol.id.get("name", "unknown-engine")
        return engine

    def _add(self, engine: _Engine) -> None:
        self._engines.add(engine)
        self._idle.put_nowait(engine)

    def _replace(self, engine: _Engine) -> None:
        """Kill ``engine`` now and start a replacement in the background.

        Synchronous so it is safe in a ``finally`` that runs during cancellation.
        """
        self._engines.discard(engine)
        engine.transport.close()  # kills the process if it is still running
        if self._closed:
            return
        task = asyncio.get_running_loop().create_task(self._respawn())
        self._respawns.add(task)
        task.add_done_callback(self._respawns.discard)

    async def _respawn(self) -> None:
        delay = 0.5
        while not self._closed:
            try:
                engine = await self._spawn()
            except EngineUnavailableError:
                logger.exception("could not restart Stockfish; retrying in %.1f s", delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, RESPAWN_MAX_DELAY_S)
                continue
            if self._closed:
                engine.transport.close()
            else:
                self._add(engine)
            return

    @staticmethod
    async def _quit(engine: _Engine) -> None:
        try:
            async with asyncio.timeout(QUIT_TIMEOUT_S):
                await engine.protocol.quit()
        except Exception:
            pass  # already dead or not responding; closing the transport kills it
        finally:
            engine.transport.close()


# The app's pool, started by app.tools.runtime. Tools look it up when they run.
_pool: Analyser | None = None


def set_engine_pool(pool: Analyser | None) -> None:
    global _pool
    _pool = pool


def get_engine_pool() -> Analyser:
    if _pool is None:
        raise RuntimeError("engine pool not started: call app.tools.runtime.start_tools() first")
    return _pool
