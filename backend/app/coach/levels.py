"""The player's level, and which steps of a deep analysis to tell at that level.

Bands follow design §1. The level used is a rating: the profile's own estimate, else the
imported PGN's Elo for the player's colour, else 1200. (The per-skill learner model replaces
this in build step 4.)

The server picks the steps; Claude only words them. Beginners hear the sacrifice, the
defender's reply and the payoff; intermediate players also get the threat, the tactics along the
line and the first only-move after the sacrifice; advanced players get every key moment. A
tactic is always shown as what it does ("the knight attacks the king and the queen"); each step
lists the tactics Claude may also name, which are the claimable ones only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from app.tools.motifs import CLAIMABLE_THEMES

Band = Literal["beginner", "intermediate", "advanced"]
DEFAULT_RATING = 1200
MAX_STEPS: dict[Band, int] = {"beginner": 3, "intermediate": 5, "advanced": 8}


def band_for(rating: int) -> Band:
    if rating < 1000:
        return "beginner"
    if rating < 1800:
        return "intermediate"
    return "advanced"


@dataclass(frozen=True)
class Level:
    rating: int
    band: Band

    @classmethod
    def from_sources(cls, profile_rating: int | None, pgn_elo: int | None) -> Level:
        rating = profile_rating or pgn_elo or DEFAULT_RATING
        return cls(rating=rating, band=band_for(rating))


@dataclass(frozen=True)
class Step:
    ply: int
    kinds: list[str]  # key-moment kinds at this ply
    template: str  # the key moments' own summaries: the text shown until Claude's arrives
    motifs: list[str]  # tactics at this ply that may be named (claimable only)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ply": self.ply,
            "kinds": self.kinds,
            "template": self.template,
            "motifs": self.motifs,
        }


# Which kinds each band hears, and how much each step matters when there are too many.
_BAND_KINDS: dict[Band, set[str]] = {
    "beginner": {"sacrifice", "defence", "payoff", "long_term"},
    "intermediate": {"sacrifice", "threat", "defence", "motif", "payoff", "long_term"},
    "advanced": {"sacrifice", "threat", "defence", "only_move", "motif", "payoff", "long_term"},
}
_PRIORITY = {
    "sacrifice": 0,
    "payoff": 1,
    "long_term": 1,
    "defence": 2,
    "threat": 3,
    "motif": 4,
    "only_move": 5,
}


def claimable_motifs(analysis: dict[str, Any], ply: int) -> list[str]:
    line = analysis.get("line") or []
    if not 1 <= ply <= len(line):
        return []
    return [m for m in line[ply - 1].get("motifs", []) if m in CLAIMABLE_THEMES]


def choose_steps(analysis: dict[str, Any], band: Band) -> list[Step]:
    """The plies to narrate at ``band``, in order, each with its template text."""
    by_ply: dict[int, list[dict[str, Any]]] = {}
    for moment in analysis.get("key_moments", []):
        by_ply.setdefault(moment["ply"], []).append(moment)

    wanted = set(_BAND_KINDS[band])
    if band == "intermediate":
        # The first only-move after the sacrifice is worth showing too.
        first_only = next(
            (
                p
                for p, ms in sorted(by_ply.items())
                if p > 1 and any(m["kind"] == "only_move" for m in ms)
            ),
            None,
        )
    else:
        first_only = None

    candidates: list[tuple[int, int, Step]] = []
    for ply, moments in sorted(by_ply.items()):
        kept = []
        for moment in moments:
            kind = moment["kind"]
            if kind in wanted or (kind == "only_move" and ply == first_only):
                kept.append(moment)
        if not kept:
            continue
        step = Step(
            ply=ply,
            kinds=[m["kind"] for m in kept],
            template=". ".join(m["summary"].rstrip(".") for m in kept) + ".",
            motifs=claimable_motifs(analysis, ply),
        )
        priority = min(_PRIORITY.get(m["kind"], 9) for m in kept)
        candidates.append((priority, ply, step))

    candidates.sort(key=lambda c: (c[0], c[1]))
    chosen = [step for _, _, step in candidates[: MAX_STEPS[band]]]
    return sorted(chosen, key=lambda s: s.ply)


def quiz_plies(analysis: dict[str, Any]) -> list[int]:
    """The mover's only-moves after the first: where "what would you play?" makes sense."""
    return [
        ply["ply"]
        for ply in analysis.get("line", [])
        if ply["ply"] > 1 and ply.get("only_move") and ply.get("by") == analysis.get("mover")
    ]
