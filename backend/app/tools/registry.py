"""Tool registry: definitions, argument checks, dispatch, timeouts and caching.

A tool is an async function ``(args, ctx) -> output``::

    @registry.tool(timeout_s=10, cacheable=True)
    async def analyze_position(args: AnalyzeInput, ctx: TurnContext) -> AnalyzeOutput:
        "Engine analysis of a position: best lines with evaluations and win%."
        ...

The argument and result models come from the type hints and the description from the
docstring. The LLM only chooses which tool to call and with what arguments. ``call``:

1. refuses calls over the turn's budget, unknown tools, and tools the current mode doesn't offer;
2. parses and validates the arguments, so FENs are checked before anything reaches the engine;
3. returns a cached result when the tool allows caching;
4. otherwise runs the handler under its timeout;
5. gives every ``PositionRef`` in the result a ``pos`` id for this turn;
6. logs the call on the context and returns a ``ToolResult``.

Every failure becomes a ``ToolError`` the model can read. Nothing raises out of ``call``
except cancellation.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar, get_type_hints

from pydantic import BaseModel, ValidationError

from app.tools.cache import ToolCache
from app.tools.context import TurnContext
from app.tools.schemas import (
    PositionRef,
    ToolError,
    ToolInput,
    ToolInputError,
    ToolOutput,
    ToolResult,
)

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 5.0
DEFAULT_CACHE_TTL_S = 7 * 24 * 60 * 60

Handler = Callable[[Any, TurnContext], Awaitable[Any]]
F = TypeVar("F", bound=Handler)


@dataclass(frozen=True)
class Tool:
    """A registered tool. Usually built by ``ToolRegistry.tool`` rather than by hand."""

    name: str
    description: str
    input_model: type[ToolInput]
    output_model: type[ToolOutput]
    handler: Handler
    timeout_s: float = DEFAULT_TIMEOUT_S
    cacheable: bool = False
    cache_ttl_s: int = DEFAULT_CACHE_TTL_S
    # Bump when the handler's output changes, so results cached by older code stop being served.
    version: int = 1

    def definition(self) -> dict[str, Any]:
        """Provider-neutral definition. The LLM adapter converts it to its own tool format."""
        schema = self.input_model.model_json_schema()
        schema.pop("title", None)
        return {"name": self.name, "description": self.description, "input_schema": schema}


class ToolRegistry:
    def __init__(self, *, cache: ToolCache | None = None, cache_namespace: str = "") -> None:
        self._tools: dict[str, Tool] = {}
        self.cache = cache
        self.cache_namespace = cache_namespace

    def configure(self, *, cache: ToolCache | None, cache_namespace: str = "") -> None:
        """Set the cache at startup.

        Put anything that changes results across all tools, such as the Stockfish version,
        in ``cache_namespace``.
        """
        self.cache = cache
        self.cache_namespace = cache_namespace

    # Registration

    def register(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            raise ValueError(f"tool {tool.name!r} is already registered")
        self._tools[tool.name] = tool
        return tool

    def tool(
        self,
        *,
        name: str | None = None,
        description: str | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        cacheable: bool = False,
        cache_ttl_s: int = DEFAULT_CACHE_TTL_S,
        version: int = 1,
    ) -> Callable[[F], F]:
        """Decorator that registers an async handler and returns it unchanged."""

        def decorator(fn: F) -> F:
            self.register(
                build_tool(
                    fn,
                    name=name,
                    description=description,
                    timeout_s=timeout_s,
                    cacheable=cacheable,
                    cache_ttl_s=cache_ttl_s,
                    version=version,
                )
            )
            return fn

        return decorator

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)

    def definitions(self, names: Iterable[str] | None = None) -> list[dict[str, Any]]:
        """Definitions to offer the model: all tools, or the subset a mode playbook allows."""
        selected = self.names() if names is None else list(names)
        missing = [n for n in selected if n not in self._tools]
        if missing:
            raise KeyError(f"unknown tools: {', '.join(missing)}")
        return [self._tools[n].definition() for n in selected]

    # Dispatch

    async def call(
        self,
        name: str,
        arguments: Mapping[str, Any] | str | bytes | None,
        ctx: TurnContext,
        *,
        call_id: str | None = None,
    ) -> ToolResult:
        """Run one tool call from the model. Always returns a result; never raises."""
        started = time.perf_counter()
        raw_arguments = dict(arguments) if isinstance(arguments, Mapping) else arguments
        if isinstance(raw_arguments, bytes):
            raw_arguments = raw_arguments.decode(errors="replace")

        def finish(
            *,
            args: dict[str, Any] | None = None,
            output: dict[str, Any] | None = None,
            error: ToolError | None = None,
            cached: bool = False,
        ) -> ToolResult:
            result = ToolResult(
                name=name,
                call_id=call_id,
                raw_arguments=raw_arguments,
                arguments=args,
                output=output,
                error=error,
                cached=cached,
                duration_ms=round((time.perf_counter() - started) * 1000, 3),
            )
            ctx.record(result)
            if error is None:
                logger.debug("tool %s ok in %.1f ms (cached=%s)", name, result.duration_ms, cached)
            else:
                logger.info("tool %s failed: %s: %s", name, error.code, error.message)
            return result

        if not ctx.try_reserve_call():
            return finish(
                error=ToolError(
                    code="budget_exhausted",
                    message=f"tool call limit for this turn ({ctx.max_tool_calls}) reached; "
                    "answer with the results you already have",
                )
            )

        tool = self._tools.get(name)
        if tool is None or not ctx.allows(name):
            return finish(
                error=ToolError(
                    code="unknown_tool" if tool is None else "tool_not_available",
                    message=f"no tool named {name!r} is available here",
                    details={"available": [n for n in self.names() if ctx.allows(n)]},
                )
            )

        try:
            args = _parse_arguments(tool.input_model, arguments)
        except ToolInputError as exc:
            return finish(error=exc.to_error())
        args_json = args.model_dump(mode="json")

        cache_key = self._cache_key(tool, args_json)
        output = await self._cache_get(tool, cache_key) if cache_key else None
        cached = output is not None

        if output is None:
            try:
                async with asyncio.timeout(tool.timeout_s):
                    raw_output = await tool.handler(args, ctx)
                output = _coerce_output(tool.output_model, raw_output)
            except TimeoutError:
                return finish(
                    args=args_json,
                    error=ToolError(
                        code="timeout", message=f"{name} did not finish within {tool.timeout_s:g}s"
                    ),
                )
            except ToolInputError as exc:
                return finish(args=args_json, error=exc.to_error())
            except Exception:
                logger.exception("tool %s raised", name)
                return finish(
                    args=args_json,
                    error=ToolError(code="internal_error", message=f"{name} failed unexpectedly"),
                )
            if cache_key:
                # Cached before pos ids are assigned: ids belong to a turn, not to the result.
                await self._cache_set(tool, cache_key, output)

        for ref in _position_refs(output):
            ref.pos = ctx.register_position(ref.fen)
        return finish(args=args_json, output=output.model_dump(mode="json"), cached=cached)

    # Cache

    def _cache_key(self, tool: Tool, args_json: dict[str, Any]) -> str | None:
        if not tool.cacheable or self.cache is None:
            return None
        # Keyed on the normalised arguments, which hold the FEN in canonical form. Repeated
        # positions hit the same entry, like a Zobrist key, and the halfmove clock still counts,
        # since it decides 50-move-rule draws.
        canonical = json.dumps(args_json, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        return f"tool:{self.cache_namespace or '-'}:{tool.name}:v{tool.version}:{digest}"

    async def _cache_get(self, tool: Tool, key: str) -> ToolOutput | None:
        assert self.cache is not None
        try:
            raw = await self.cache.get(key)
        except Exception:
            logger.warning("tool cache read failed for %s", tool.name, exc_info=True)
            return None
        if raw is None:
            return None
        try:
            return tool.output_model.model_validate_json(raw)
        except ValidationError:
            logger.warning("ignoring cached %s result that no longer fits its model", tool.name)
            return None

    async def _cache_set(self, tool: Tool, key: str, output: ToolOutput) -> None:
        assert self.cache is not None
        try:
            await self.cache.set(key, output.model_dump_json(), tool.cache_ttl_s)
        except Exception:
            logger.warning("tool cache write failed for %s", tool.name, exc_info=True)


def build_tool(
    fn: Handler,
    *,
    name: str | None = None,
    description: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    cacheable: bool = False,
    cache_ttl_s: int = DEFAULT_CACHE_TTL_S,
    version: int = 1,
) -> Tool:
    """Build a ``Tool`` from an async handler, reading its models from the type hints."""
    label = getattr(fn, "__qualname__", repr(fn))
    if not inspect.iscoroutinefunction(fn):
        raise TypeError(f"tool {label} must be an async function")
    params = list(inspect.signature(fn).parameters.values())
    if len(params) != 2:
        raise TypeError(f"tool {label} must take exactly two parameters: (args, ctx)")
    hints = get_type_hints(fn)
    input_model = hints.get(params[0].name)
    output_model = hints.get("return")
    if not (isinstance(input_model, type) and issubclass(input_model, ToolInput)):
        raise TypeError(f"tool {label}: annotate the first parameter with a ToolInput subclass")
    if not (isinstance(output_model, type) and issubclass(output_model, ToolOutput)):
        raise TypeError(f"tool {label}: annotate the return type with a ToolOutput subclass")
    doc = description or inspect.getdoc(fn)
    if not doc:
        raise TypeError(f"tool {label} needs a description or a docstring")
    if timeout_s <= 0:
        raise ValueError(f"tool {label}: timeout_s must be positive")
    return Tool(
        name=name or fn.__name__,
        description=doc,
        input_model=input_model,
        output_model=output_model,
        handler=fn,
        timeout_s=timeout_s,
        cacheable=cacheable,
        cache_ttl_s=cache_ttl_s,
        version=version,
    )


def _parse_arguments(
    model: type[ToolInput], arguments: Mapping[str, Any] | str | bytes | None
) -> ToolInput:
    data: Any
    if arguments is None:
        data = {}
    elif isinstance(arguments, str | bytes):
        try:
            data = json.loads(arguments) if arguments.strip() else {}
        except json.JSONDecodeError as exc:
            raise ToolInputError(
                "invalid_arguments", f"arguments are not valid JSON ({exc.msg})"
            ) from None
    elif isinstance(arguments, Mapping):
        data = dict(arguments)
    else:
        data = arguments
    if not isinstance(data, dict):
        raise ToolInputError("invalid_arguments", "arguments must be a JSON object")
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        errors = [
            {"field": ".".join(str(p) for p in err["loc"]) or "(arguments)", "problem": err["msg"]}
            for err in exc.errors(include_url=False)
        ]
        raise ToolInputError(
            "invalid_arguments", "arguments failed validation", errors=errors
        ) from None


def _coerce_output(model: type[ToolOutput], value: Any) -> ToolOutput:
    if isinstance(value, model):
        return value
    if isinstance(value, BaseModel):
        value = value.model_dump()
    return model.model_validate(value)


def _position_refs(value: Any) -> Iterator[PositionRef]:
    if isinstance(value, PositionRef):
        yield value
    elif isinstance(value, BaseModel):
        for field_name in type(value).model_fields:
            yield from _position_refs(getattr(value, field_name))
    elif isinstance(value, dict):
        for item in value.values():
            yield from _position_refs(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _position_refs(item)


# The app's registry. Tool modules register into it when imported; tests make their own.
registry = ToolRegistry()
