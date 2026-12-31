"""App settings, read from the environment once at startup.

Like ``EngineConfig.from_env``: unset or empty variables keep the defaults. The API doesn't
read ``backend/.env`` itself; export the variables, or run ``uv run --env-file .env ...``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

LLMKind = Literal["anthropic", "fake"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]

DEFAULT_MODEL = "claude-opus-5-5"
# Which model serves each kind of LLM call (design §4.5, model routing). One model for now;
# cheaper models can take routine routes later without touching the code.
DEFAULT_MODELS: Mapping[str, str] = {
    "narration": DEFAULT_MODEL,
    "ask": DEFAULT_MODEL,
    "review": DEFAULT_MODEL,
}
DEFAULT_CORS_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")


@dataclass(frozen=True)
class Settings:
    # "dev": every request is the one local dev user. Real login replaces api.deps.current_user.
    auth_mode: Literal["dev"] = "dev"
    # "fake" runs without API credentials: scripted narration, for tests and the e2e smoke test.
    coach_llm: LLMKind = "fake"
    models: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_MODELS))
    effort: Effort = "medium"
    # LLM turns (narrations and questions) per user per day (design §4.4).
    daily_llm_turns: int = 200
    redis_url: str = "redis://localhost:6379/0"
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS

    def model_for(self, route: str) -> str:
        return self.models.get(route, DEFAULT_MODEL)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        """Read ``AUTH_MODE``, ``COACH_LLM``, ``COACH_MODELS`` (``route=model,...``),
        ``COACH_EFFORT``, ``DAILY_LLM_TURNS``, ``REDIS_URL`` and ``CORS_ORIGINS``."""
        env = os.environ if environ is None else environ

        def get(name: str) -> str:
            return env.get(name, "").strip()

        values: dict = {}
        if auth := get("AUTH_MODE"):
            if auth != "dev":
                raise ValueError(f"AUTH_MODE must be 'dev' (no real login yet), got {auth!r}")
            values["auth_mode"] = auth
        if llm := get("COACH_LLM"):
            if llm not in ("anthropic", "fake"):
                raise ValueError(f"COACH_LLM must be 'anthropic' or 'fake', got {llm!r}")
            values["coach_llm"] = llm
        if routes := get("COACH_MODELS"):
            models = dict(DEFAULT_MODELS)
            for item in routes.split(","):
                route, sep, model = item.partition("=")
                if not sep or not route.strip() or not model.strip():
                    raise ValueError(f"COACH_MODELS entries look like route=model, got {item!r}")
                models[route.strip()] = model.strip()
            values["models"] = models
        if effort := get("COACH_EFFORT"):
            if effort not in ("low", "medium", "high", "xhigh", "max"):
                raise ValueError(f"COACH_EFFORT must be low..max, got {effort!r}")
            values["effort"] = effort
        if turns := get("DAILY_LLM_TURNS"):
            try:
                values["daily_llm_turns"] = int(turns)
            except ValueError:
                raise ValueError(f"DAILY_LLM_TURNS must be an integer, got {turns!r}") from None
        if redis_url := get("REDIS_URL"):
            values["redis_url"] = redis_url
        if origins := get("CORS_ORIGINS"):
            values["cors_origins"] = tuple(o.strip() for o in origins.split(",") if o.strip())
        return cls(**values)
