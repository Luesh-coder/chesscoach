"""Tactical motif detection. See ``detectors`` for the definitions and ``tool`` for the
``detect_motifs`` tool."""

from app.tools.motifs.detectors import DETECTED_THEMES, Motif, detect

# Themes whose detector agrees with Lichess's tags well enough (precision >= 0.85 in
# scripts/eval_motifs.py) for the claim checker to trust them. From the eval on the full bank,
# 2026-12-13 (500 tagged puzzles per theme, 20k random ones): discoveredCheck 0.89, smotheredMate
# 0.99, doubleCheck and the mates 0.99-1.0; sacrifice 0.90 at recall 0.99 (1000 tagged, 40k
# random). Below the bar: fork 0.77, pin 0.76, backRankMate 0.60, discoveredAttack 0.57, skewer
# 0.43, hangingPiece 0.37. Lichess tags a puzzle's main idea only, and a hand check of those
# themes' disagreements found mostly real motifs filed under another theme, so these are lower
# bounds. Of sacrifice's disagreements, about 7 in 12 were real sacrifices left untagged (e.g. a
# queen given for mate); the rest were exchanges won back over two squares.
_MEASURED_THEMES = frozenset(
    {
        "discoveredCheck",
        "doubleCheck",
        "mate",
        "mateIn1",
        "mateIn2",
        "mateIn3",
        "mateIn4",
        "mateIn5",
        "sacrifice",
        "smotheredMate",
    }
)

# Themes below the bar that are trusted on a hand check of their disagreements with Lichess
# (scripts/eval_motifs.py --examples N; the user approved adding them on 2026-12-14):
# - backRankMate (recall 1.00): all 18 disagreements checked were textbook back-rank mates that
#   Lichess filed under mateIn2 or another theme.
# - skewer (recall 0.97, measured precision 0.43): of 38 disagreements checked, 35 were real
#   skewers (usually a check that wins the rook or queen behind the king, filed under deflection
#   or a bare rookEndgame), 2 were borderline and 1 was a queen attacking a defended queen: only a
#   trade, now excluded by the detector. That puts the real precision at about 0.95.
HAND_CHECKED_THEMES: frozenset[str] = frozenset({"backRankMate", "skewer"})

CLAIMABLE_THEMES: frozenset[str] = _MEASURED_THEMES | HAND_CHECKED_THEMES

__all__ = ["CLAIMABLE_THEMES", "DETECTED_THEMES", "HAND_CHECKED_THEMES", "Motif", "detect"]
