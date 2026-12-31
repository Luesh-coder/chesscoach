"""The coach's prompts, as versioned markdown. Bump ``PROMPT_VERSION`` whenever a file here
changes: it is stored with every answer and is part of the narration cache key, so cached
narrations from older prompts stop being served."""

from __future__ import annotations

from functools import cache
from pathlib import Path

from app.coach.levels import Band

PROMPT_VERSION = 6
_DIR = Path(__file__).parent


@cache
def _read(name: str) -> str:
    return (_DIR / name).read_text().strip()


def system_prompt(task: str, band: Band) -> str:
    """The system prompt for ``task`` ("deep_narration", "ask" or "game_review") at ``band``.
    Identical for every request with the same arguments, so it can be cached."""
    return "\n\n".join((_read("persona.md"), _read(f"levels/{band}.md"), _read(f"{task}.md")))
