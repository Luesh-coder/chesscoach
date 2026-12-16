import asyncio
import json
import logging

import chess
import pytest
from pydantic import Field

from app.tools.cache import InMemoryToolCache
from app.tools.context import TurnContext
from app.tools.registry import ToolRegistry, build_tool
from app.tools.schemas import FEN, PositionRef, ToolInput, ToolInputError, ToolOutput

START = chess.STARTING_FEN
AFTER_E4_WITH_EP = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
AFTER_E4 = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
NO_BLACK_KING = "8/8/8/8/8/8/8/K7 w - - 0 1"


class EchoInput(ToolInput):
    fen: FEN
    n: int = Field(default=1, ge=1, le=5, description="How many child positions to return.")


class EchoOutput(ToolOutput):
    position: PositionRef
    children: list[PositionRef]


class EmptyInput(ToolInput):
    pass


class EmptyOutput(ToolOutput):
    pass


class Calls:
    def __init__(self) -> None:
        self.count = 0


@pytest.fixture
def calls() -> Calls:
    return Calls()


@pytest.fixture
def make_registry(calls):
    """Registry with one cacheable 'echo' tool that counts how often it really runs."""

    def make(*, cache=None, namespace="", cacheable=True) -> ToolRegistry:
        reg = ToolRegistry(cache=cache, cache_namespace=namespace)

        @reg.tool(cacheable=cacheable)
        async def echo(args: EchoInput, ctx: TurnContext) -> EchoOutput:
            """Return a position and the positions after its first n legal moves."""
            calls.count += 1
            board = chess.Board(args.fen)
            children = []
            for move in list(board.legal_moves)[: args.n]:
                board.push(move)
                children.append(PositionRef.from_board(board))
                board.pop()
            return EchoOutput(position=PositionRef.from_board(board), children=children)

        return reg

    return make


# Registration and definitions


def test_decorator_reads_models_and_docstring(make_registry):
    tool = make_registry().get("echo")
    assert tool.input_model is EchoInput
    assert tool.output_model is EchoOutput
    assert tool.description.startswith("Return a position")
    assert tool.cacheable


def test_definitions_are_provider_neutral(make_registry):
    [definition] = make_registry().definitions()
    assert definition["name"] == "echo"
    schema = definition["input_schema"]
    assert "title" not in schema
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["fen"]
    assert set(schema["properties"]) == {"fen", "n"}


def test_definitions_for_a_subset(make_registry):
    reg = make_registry()
    assert [d["name"] for d in reg.definitions(["echo"])] == ["echo"]
    with pytest.raises(KeyError, match="nope"):
        reg.definitions(["nope"])


def test_duplicate_names_are_refused(make_registry):
    reg = make_registry()
    with pytest.raises(ValueError, match="already registered"):
        reg.register(reg.get("echo"))


def test_handlers_must_be_async():
    def sync_tool(args: EmptyInput, ctx: TurnContext) -> EmptyOutput:
        """Not async."""

    with pytest.raises(TypeError, match="async"):
        build_tool(sync_tool)


def test_handlers_need_model_type_hints():
    async def untyped(args, ctx):
        """No type hints."""

    with pytest.raises(TypeError, match="ToolInput"):
        build_tool(untyped)


def test_handlers_need_a_description():
    async def undocumented(args: EmptyInput, ctx: TurnContext) -> EmptyOutput:
        return EmptyOutput()

    with pytest.raises(TypeError, match="docstring"):
        build_tool(undocumented)


def test_handlers_take_args_and_ctx():
    async def one_param(args: EmptyInput) -> EmptyOutput:
        """Missing ctx."""

    with pytest.raises(TypeError, match="two parameters"):
        build_tool(one_param)


# Successful calls


async def test_call_returns_output_with_position_ids(make_registry):
    reg = make_registry()
    ctx = TurnContext.start(initial_fen=START)
    result = await reg.call("echo", {"fen": START, "n": 2}, ctx, call_id="c1")

    assert result.ok, result.error
    assert result.call_id == "c1"
    assert result.arguments == {"fen": START, "n": 2}
    assert result.output["position"]["pos"] == 1  # the session board, registered by start()
    assert [c["pos"] for c in result.output["children"]] == [2, 3]
    assert ctx.tool_calls == [result]
    assert json.loads(result.content())["position"]["fen"] == START


async def test_arguments_may_be_a_json_string(make_registry):
    result = await make_registry().call("echo", json.dumps({"fen": START}), TurnContext())
    assert result.ok


async def test_fen_is_normalised_before_the_handler_sees_it(make_registry):
    result = await make_registry().call("echo", {"fen": AFTER_E4_WITH_EP}, TurnContext())
    assert result.arguments["fen"] == AFTER_E4


async def test_handler_may_return_a_dict():
    reg = ToolRegistry()

    async def plain(args: EmptyInput, ctx: TurnContext) -> EchoOutput:
        """Returns a dict instead of the model."""
        return {"position": {"fen": START, "side_to_move": "white"}, "children": []}

    reg.register(build_tool(plain))
    result = await reg.call("plain", {}, TurnContext())
    assert result.ok
    assert result.output["position"]["pos"] == 1


# Bad arguments


async def test_invalid_json_arguments(make_registry):
    result = await make_registry().call("echo", "{nope", TurnContext())
    assert result.error.code == "invalid_arguments"
    assert "not valid JSON" in result.error.message
    assert result.raw_arguments == "{nope"


async def test_arguments_must_be_an_object(make_registry):
    result = await make_registry().call("echo", "[1, 2]", TurnContext())
    assert result.error.code == "invalid_arguments"


async def test_validation_errors_name_the_field(make_registry):
    result = await make_registry().call("echo", {"fen": START, "n": 9}, TurnContext())
    assert result.error.code == "invalid_arguments"
    assert [e["field"] for e in result.error.details["errors"]] == ["n"]
    assert result.arguments is None


async def test_impossible_fen_never_reaches_the_handler(make_registry, calls):
    result = await make_registry().call("echo", {"fen": NO_BLACK_KING}, TurnContext())
    assert result.error.code == "invalid_arguments"
    assert "impossible position" in result.error.details["errors"][0]["problem"]
    assert calls.count == 0


# Refused calls


async def test_unknown_tool_lists_what_is_available(make_registry):
    result = await make_registry().call("analyse", {}, TurnContext())
    assert result.error.code == "unknown_tool"
    assert result.error.details == {"available": ["echo"]}


async def test_tool_outside_the_mode_is_refused(make_registry, calls):
    ctx = TurnContext(allowed_tools=frozenset({"something_else"}))
    result = await make_registry().call("echo", {"fen": START}, ctx)
    assert result.error.code == "tool_not_available"
    assert result.error.details == {"available": []}
    assert calls.count == 0


async def test_every_call_counts_against_the_budget(make_registry):
    reg = make_registry()
    ctx = TurnContext(max_tool_calls=2)
    first = await reg.call("echo", {"fen": START}, ctx)
    second = await reg.call("echo", {"fen": "bad"}, ctx)
    third = await reg.call("echo", {"fen": START}, ctx)

    assert first.ok
    assert second.error.code == "invalid_arguments"
    assert third.error.code == "budget_exhausted"
    assert len(ctx.tool_calls) == 3


async def test_budget_holds_for_parallel_calls():
    reg = ToolRegistry()
    started = 0

    async def slowish(args: EmptyInput, ctx: TurnContext) -> EmptyOutput:
        """Sleeps briefly."""
        nonlocal started
        started += 1
        await asyncio.sleep(0.01)
        return EmptyOutput()

    reg.register(build_tool(slowish))
    ctx = TurnContext(max_tool_calls=2)
    results = await asyncio.gather(*(reg.call("slowish", {}, ctx) for _ in range(3)))

    assert started == 2
    outcomes = sorted(r.error.code if r.error else "ok" for r in results)
    assert outcomes == ["budget_exhausted", "ok", "ok"]


# Handler failures


async def test_tool_input_error_reaches_the_model():
    reg = ToolRegistry()

    async def strict(args: EmptyInput, ctx: TurnContext) -> EmptyOutput:
        """Always refuses."""
        raise ToolInputError("illegal_move", "e2e5 is not legal here", move="e2e5")

    reg.register(build_tool(strict))
    result = await reg.call("strict", {}, TurnContext())
    assert result.error.model_dump() == {
        "code": "illegal_move",
        "message": "e2e5 is not legal here",
        "details": {"move": "e2e5"},
    }


async def test_unexpected_exception_is_logged_not_shown(caplog):
    reg = ToolRegistry()

    async def broken(args: EmptyInput, ctx: TurnContext) -> EmptyOutput:
        """Always crashes."""
        raise RuntimeError("database password is hunter2")

    reg.register(build_tool(broken))
    with caplog.at_level(logging.ERROR, logger="app.tools.registry"):
        result = await reg.call("broken", {}, TurnContext())

    assert result.error.code == "internal_error"
    assert "hunter2" not in result.content()
    assert "hunter2" in caplog.text


async def test_timeout():
    reg = ToolRegistry()

    async def slow(args: EmptyInput, ctx: TurnContext) -> EmptyOutput:
        """Takes too long."""
        await asyncio.sleep(5)
        return EmptyOutput()

    reg.register(build_tool(slow, timeout_s=0.05))
    result = await reg.call("slow", {}, TurnContext())
    assert result.error.code == "timeout"
    assert result.duration_ms < 1000


async def test_output_that_does_not_fit_its_model_is_an_internal_error():
    reg = ToolRegistry()

    async def sloppy(args: EmptyInput, ctx: TurnContext) -> EchoOutput:
        """Returns the wrong shape."""
        return {"wrong": 1}

    reg.register(build_tool(sloppy))
    result = await reg.call("sloppy", {}, TurnContext())
    assert result.error.code == "internal_error"


# Caching


async def test_cache_hit_skips_the_handler_and_uses_fresh_ids(make_registry, calls):
    reg = make_registry(cache=InMemoryToolCache())
    first = await reg.call("echo", {"fen": START}, TurnContext.start(initial_fen=AFTER_E4))
    second_ctx = TurnContext()
    second = await reg.call("echo", {"fen": START}, second_ctx)

    assert calls.count == 1
    assert not first.cached
    assert second.cached
    assert first.output["position"]["pos"] == 2  # AFTER_E4 was pos 1 in that turn
    assert second.output["position"]["pos"] == 1  # ids come from the new turn, not the cache
    assert second_ctx.positions[1] == START


async def test_cache_key_uses_the_normalised_fen(make_registry, calls):
    reg = make_registry(cache=InMemoryToolCache())
    await reg.call("echo", {"fen": AFTER_E4_WITH_EP}, TurnContext())
    result = await reg.call("echo", {"fen": AFTER_E4}, TurnContext())
    assert result.cached
    assert calls.count == 1


async def test_cache_namespace_separates_entries(make_registry, calls):
    cache = InMemoryToolCache()
    await make_registry(cache=cache, namespace="sf19").call("echo", {"fen": START}, TurnContext())
    result = await make_registry(cache=cache, namespace="sf20").call(
        "echo", {"fen": START}, TurnContext()
    )
    assert not result.cached
    assert calls.count == 2


async def test_tools_are_not_cached_unless_they_opt_in(make_registry, calls):
    reg = make_registry(cache=InMemoryToolCache(), cacheable=False)
    await reg.call("echo", {"fen": START}, TurnContext())
    result = await reg.call("echo", {"fen": START}, TurnContext())
    assert not result.cached
    assert calls.count == 2


class BrokenCache:
    async def get(self, key):
        raise ConnectionError("redis is down")

    async def set(self, key, value, ttl_s):
        raise ConnectionError("redis is down")


async def test_cache_failure_does_not_break_the_tool(make_registry):
    result = await make_registry(cache=BrokenCache()).call("echo", {"fen": START}, TurnContext())
    assert result.ok
    assert not result.cached


class StaleCache:
    async def get(self, key):
        return '{"shape": "from an older version"}'

    async def set(self, key, value, ttl_s):
        pass


async def test_stale_cache_entry_is_ignored(make_registry, calls):
    result = await make_registry(cache=StaleCache()).call("echo", {"fen": START}, TurnContext())
    assert result.ok
    assert not result.cached
    assert calls.count == 1
