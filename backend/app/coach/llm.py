"""The LLM adapter: one small interface over Claude, plus a scripted fake.

The coach makes two kinds of call (``route``): ``narration``, one structured-output request
per deep analysis, and ``ask``, the tool loop for a player's question. Both go through
``LLM.complete``. ``AnthropicLLM`` follows the Claude API guidance for this project:

- the Messages API, streamed and collected with ``get_final_message()`` (answers are checked
  before anything reaches the player, so tokens are never forwarded as they arrive);
- adaptive thinking (Claude Opus 5.5 can't turn it off) with ``output_config.effort``;
- server-side refusal fallbacks (``fallbacks: "default"``), so a rare false-positive refusal
  is retried on another model instead of failing the turn;
- ``cache_control`` on the system prompt, which stays byte-identical across requests;
- ``eager_input_streaming`` on tools; the tool registry validates every input anyway.

Within one turn the assistant's content blocks are appended back unchanged, thinking blocks
included. Earlier turns are replayed as plain text, with no thinking blocks at all, which the
API accepts (dropping all of them keeps later blocks valid).
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.settings import Settings

logger = logging.getLogger(__name__)

REFUSAL_FALLBACK_BETA = "server-side-fallback-2026-07-01"

# Dollars per million tokens: input, output, cache read, 5-minute cache write.
# From the API price list (2026-12); unknown models are logged at zero cost.
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "fake": (0.0, 0.0, 0.0, 0.0),  # FakeLLM
}


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def cost_usd(self, model: str) -> float:
        prices = PRICES.get(model)
        if prices is None:
            logger.warning("no price for model %s; logging zero cost", model)
            return 0.0
        p_in, p_out, p_read, p_write = prices
        return (
            self.input_tokens * p_in
            + self.output_tokens * p_out
            + self.cache_read_tokens * p_read
            + self.cache_write_tokens * p_write
        ) / 1_000_000


@dataclass(frozen=True)
class ToolUse:
    id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True)
class LLMRequest:
    route: str  # "narration" or "ask": picks the model (Settings.models)
    system: str
    messages: list[dict[str, Any]]
    tools: Sequence[dict[str, Any]] = ()
    output_schema: dict[str, Any] | None = None  # structured output (JSON schema)
    max_tokens: int = 16_000


@dataclass
class LLMResponse:
    content: list[Any]  # content blocks, to append back unchanged within the turn
    stop_reason: str | None
    model: str
    usage: Usage = field(default_factory=Usage)
    latency_ms: int = 0
    details: dict[str, Any] = field(default_factory=dict)  # e.g. which model served a fallback

    @property
    def text(self) -> str:
        return "".join(_field(b, "text") or "" for b in self.content if _field(b, "type") == "text")

    @property
    def tool_uses(self) -> list[ToolUse]:
        return [
            ToolUse(id=_field(b, "id"), name=_field(b, "name"), input=_field(b, "input") or {})
            for b in self.content
            if _field(b, "type") == "tool_use"
        ]

    def content_dicts(self) -> list[dict[str, Any]]:
        """The content as plain JSON, for storage."""
        out = []
        for block in self.content:
            if isinstance(block, dict):
                out.append(block)
            else:
                out.append(block.model_dump(mode="json", exclude_none=True))
        return out


def _field(block: Any, name: str) -> Any:
    return block.get(name) if isinstance(block, dict) else getattr(block, name, None)


class LLM(Protocol):
    def model_for(self, route: str) -> str:
        """The model that answers ``route``: part of every cache key for generated text."""
        ...

    async def complete(self, request: LLMRequest) -> LLMResponse: ...

    async def close(self) -> None: ...


class AnthropicLLM:
    """Claude through the official SDK. Credentials come from the environment
    (``ANTHROPIC_API_KEY``, or an ``ant auth login`` profile)."""

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        if client is None:
            from anthropic import AsyncAnthropic

            client = AsyncAnthropic()
        self._client = client
        self._settings = settings

    def model_for(self, route: str) -> str:
        return self._settings.model_for(route)

    async def complete(self, request: LLMRequest) -> LLMResponse:
        model = self._settings.model_for(request.route)
        output_config: dict[str, Any] = {"effort": self._settings.effort}
        if request.output_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": request.output_schema}
        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": request.max_tokens,
            "system": [
                {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
            ],
            "messages": request.messages,
            "output_config": output_config,
            "betas": [REFUSAL_FALLBACK_BETA],
            "fallbacks": "default",
        }
        if request.tools:
            kwargs["tools"] = [{**tool, "eager_input_streaming": True} for tool in request.tools]
        started = time.perf_counter()
        async with self._client.beta.messages.stream(**kwargs) as stream:
            message = await stream.get_final_message()
        latency_ms = round((time.perf_counter() - started) * 1000)
        usage = message.usage
        details: dict[str, Any] = {"request_id": getattr(message, "_request_id", None)}
        if message.model != model:
            details["served_by"] = message.model  # a refusal fallback answered
        return LLMResponse(
            content=list(message.content),
            stop_reason=message.stop_reason,
            model=message.model,
            usage=Usage(
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_read_tokens=usage.cache_read_input_tokens or 0,
                cache_write_tokens=usage.cache_creation_input_tokens or 0,
            ),
            latency_ms=latency_ms,
            details=details,
        )

    async def close(self) -> None:
        await self._client.close()


Responder = Callable[[LLMRequest], "LLMResponse | dict[str, Any] | str"]


class FakeLLM:
    """A scripted LLM for tests and for running the app without credentials.

    ``responder`` maps a request to a reply: an ``LLMResponse``, a structured-output object
    (sent back as JSON text), or plain text. Without one, narration requests get an empty
    narration (so the walkthrough keeps its template text), and a question gets the engine's
    view of the position asked about (pos 1): the fake coach asks analyze_position, then answers
    with its first line (see ``_fake_answer``).
    Every request is kept in ``requests`` for tests to inspect.
    """

    model = "fake"

    def __init__(self, responder: Responder | None = None) -> None:
        self._responder = responder or _default_reply
        self.requests: list[LLMRequest] = []

    def model_for(self, route: str) -> str:
        return self.model

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        reply = self._responder(request)
        if isinstance(reply, LLMResponse):
            return reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return LLMResponse(
            content=[{"type": "text", "text": text}],
            stop_reason="end_turn",
            model=self.model,
            usage=Usage(input_tokens=100, output_tokens=50),
        )

    async def close(self) -> None:
        return None


NOT_CONNECTED = "The coach's language model isn't connected (COACH_LLM=fake)."
_POS_1_FEN = re.compile(r"[Pp]osition[^\n]* \(pos 1\): (.+?), (?:white|black) to move")


def _default_reply(request: LLMRequest) -> LLMResponse | dict[str, Any] | str:
    if request.route == "narration":
        return {"headline": "", "steps": [], "takeaway": ""}
    if request.route == "review":
        return {"overview": NOT_CONNECTED, "went_well": "", "work_on": "", "lesson": ""}
    return _fake_answer(request)


def _fake_answer(request: LLMRequest) -> LLMResponse | dict[str, Any]:
    """Ask analyze_position about pos 1, then answer with its first line: a card with one point,
    its arrow and the line to step through. Enough to run the answer card without Claude."""
    plain = {"summary": NOT_CONNECTED, "points": [], "next_step": "", "lesson": ""}
    last = request.messages[-1] if request.messages else {}
    content = last.get("content")
    if isinstance(content, str):
        fen = _POS_1_FEN.search(content)
        if fen is None:
            return plain
        args = {"fen": fen.group(1), "multipv": 1}
        return tool_use_response(("fake-1", "analyze_position", args))
    try:
        output = json.loads(content[0]["content"])
        pos, top = output["position"]["pos"], output["lines"][0]
    except (KeyError, IndexError, TypeError, ValueError):
        return plain
    moves = top["pv"][:4]
    notes = ["The engine's first choice here.", "The reply it expects."][: len(moves)]
    return {
        "summary": f"{NOT_CONNECTED} Here is the engine's view instead.",
        "points": [
            {
                "text": f"The engine's first choice is [[move:{top['move']}|pos:{pos}]].",
                "board": {
                    "pos": pos,
                    "arrows": [{"from": top["uci"][:2], "to": top["uci"][2:4]}],
                    "highlights": [],
                },
                "line": {"pos": pos, "moves": moves, "notes": notes},
            }
        ],
        "next_step": "Step through the engine's line to see how it goes on.",
        "lesson": "",
    }


def tool_use_response(*calls: tuple[str, str, dict[str, Any]], text: str = "") -> LLMResponse:
    """A fake reply that calls tools: ``(id, name, input)`` per call. For tests."""
    content: list[Any] = [{"type": "text", "text": text}] if text else []
    content += [{"type": "tool_use", "id": i, "name": n, "input": a} for i, n, a in calls]
    return LLMResponse(content=content, stop_reason="tool_use", model=FakeLLM.model)
