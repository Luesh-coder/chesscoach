"""The claim checker (design §4.4): every chess fact in a coach text must trace back to a tool
result from the same turn.

Rules, each reported with a code the repair prompt and the logs use:

``bad_tag``          a move tag that isn't ``[[move:SAN|pos:N]]``.
``unknown_position`` a tag whose ``pos`` the turn never returned.
``illegal_move``     a tagged move that isn't legal in its position.
``untagged_move``    a piece move, capture, promotion or castling written without a tag.
                     (Plain pawn pushes such as "e4" read the same as square names, so they
                     can't be told apart and aren't flagged.)
``unsupported_pct``  a percentage that no tool output this turn contains (within 1 point,
                     for rounding).
``unclaimable_motif`` a tactic named that the claim checker can't trust (not in
                     ``CLAIMABLE_THEMES``).
``unreported_motif`` a trusted tactic named that no tool reported this turn.
``only_move``        "only move" or "forced" said of a move the tools didn't mark as the only
                     good move.
``best_move``        "best move" said of a move the tools didn't give as the best.

A claim is about the tagged move nearest to it in the same sentence; a claim with no tagged
move beside it can't be checked, so it fails.

``Facts.from_outputs`` gathers what the tools established: positions come from the turn's
``TurnContext``, everything else from the tool outputs.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import chess

from app.tools.motifs import CLAIMABLE_THEMES

PCT_TOLERANCE = 1.0

TAG_RE = re.compile(r"\[\[move:([^|\]\s]+)\|pos:(\d+)\]\]")
ANY_TAG_RE = re.compile(r"\[\[[^\]]*\]\]")
# Piece moves, pawn captures, promotions, castling. Not plain pawn pushes (see above).
UNTAGGED_RE = re.compile(
    r"(?<![\w\[|:])(?:"
    r"[KQRBN][a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?"
    r"|[a-h]x[a-h][1-8](?:=[QRBN])?"
    r"|[a-h][18]=[QRBN]"
    r"|O-O(?:-O)?|0-0(?:-0)?"
    r")[+#]?(?![\w])"
)
PCT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s?%")
# A sentence or clause ends at . ! ? or ; followed by a space or the end ("84.3%" doesn't
# end one). Run on the text with its tags blanked out.
SENTENCE_RE = re.compile(r"(?:[^.!?;]|[.!?;](?=\S))+(?:[.!?;]+|$)")
ONLY_MOVE_RE = re.compile(
    r"\bonly (?:good |real |winning )?(?:move|reply)\b|\bis forced\b|\bforced (?:move|reply)\b",
    re.IGNORECASE,
)
BEST_MOVE_RE = re.compile(r"\b(?:the )?best move\b", re.IGNORECASE)

# Words that name a tactic, mapped to Lichess theme keys. Longest phrases first.
MOTIF_WORDS: tuple[tuple[str, str], ...] = (
    (r"back[- ]rank mate", "backRankMate"),
    (r"smothered mate", "smotheredMate"),
    (r"discovered check", "discoveredCheck"),
    (r"discovered attack", "discoveredAttack"),
    (r"double check", "doubleCheck"),
    (r"hanging piece|hangs|hanging", "hangingPiece"),
    (r"fork(?:s|ed|ing)?", "fork"),
    (r"pin(?:s|ned|ning)?", "pin"),
    (r"skewer(?:s|ed|ing)?", "skewer"),
    (r"sacrific(?:e|es|ed|ing)", "sacrifice"),
    (r"(?:check)?mate(?:s|d)?", "mate"),
)
_MOTIF_RES = [
    (re.compile(rf"\b(?:{words})\b", re.IGNORECASE), theme) for words, theme in MOTIF_WORDS
]
_PCT_KEYS = {"with_move", "without_move", "if_accepted", "if_declined", "end_of_line"}


@dataclass(frozen=True)
class Problem:
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


@dataclass
class Facts:
    """What this turn's tools established."""

    positions: Mapping[int, str]  # pos id -> FEN
    percentages: set[float] = field(default_factory=set)
    themes: set[str] = field(default_factory=set)  # tactics a tool reported
    only_moves: set[tuple[int, str]] = field(default_factory=set)  # (pos, SAN)
    best_moves: set[tuple[int, str]] = field(default_factory=set)  # (pos, SAN)

    @classmethod
    def from_outputs(cls, positions: Mapping[int, str], outputs: Iterable[Any]) -> Facts:
        facts = cls(positions=dict(positions))
        for output in outputs:
            facts.add_output(output)
        return facts

    def add_output(self, output: Any) -> None:
        _collect_percentages(output, self.percentages, False)
        self._collect_themes(output)
        if isinstance(output, dict):
            self._collect_moves(output)

    def _collect_themes(self, node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "motifs" and isinstance(value, list):
                    for item in value:
                        theme = item.get("theme") if isinstance(item, dict) else item
                        if isinstance(theme, str):
                            self.themes.add(theme)
                            if theme.startswith("mateIn") or theme in ("backRankMate",):
                                self.themes.add("mate")
                elif key == "sacrifice" and value:
                    self.themes.add("sacrifice")
                elif key == "ends_in" and value == "checkmate":
                    self.themes.add("mate")
                elif key == "payoff" and isinstance(value, dict) and value.get("kind") == "mate":
                    self.themes.add("mate")
                elif key == "mate" and isinstance(value, int) and value != 0:
                    self.themes.add("mate")
                self._collect_themes(value)
        elif isinstance(node, list):
            for item in node:
                self._collect_themes(item)

    def _collect_moves(self, output: dict[str, Any]) -> None:
        # evaluate_move and deep_analysis: the judged move at ``position``.
        position = _pos(output.get("position"))
        verdict = output.get("verdict") if isinstance(output.get("verdict"), dict) else output
        if position is not None and isinstance(output.get("move"), str):
            if verdict.get("only_move"):
                self.only_moves.add((position, output["move"]))
            if verdict.get("is_best"):
                self.best_moves.add((position, output["move"]))
        if position is not None and isinstance(output.get("best_move"), str):
            self.best_moves.add((position, output["best_move"]))
        # analyze_position: the first line is the best move.
        lines = output.get("lines")
        if position is not None and isinstance(lines, list) and lines:
            first = lines[0]
            if isinstance(first, dict) and isinstance(first.get("move"), str):
                self.best_moves.add((position, first["move"]))
        # deep_analysis: each ply of the line.
        for ply in output.get("line") or []:
            if not isinstance(ply, dict):
                continue
            pos = _pos(ply.get("position"))
            if pos is None or not isinstance(ply.get("move"), str):
                continue
            if ply.get("only_move"):
                self.only_moves.add((pos, ply["move"]))
            if ply.get("is_best"):
                self.best_moves.add((pos, ply["move"]))


def _pos(ref: Any) -> int | None:
    if isinstance(ref, dict) and isinstance(ref.get("pos"), int):
        return ref["pos"]
    return None


def _collect_percentages(node: Any, out: set[float], in_pct: bool) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            pct_key = "win_pct" in key or key in _PCT_KEYS
            if isinstance(value, int | float) and not isinstance(value, bool):
                if in_pct or pct_key:
                    out.add(float(value))
            else:
                _collect_percentages(value, out, in_pct or pct_key)
    elif isinstance(node, list):
        for item in node:
            _collect_percentages(item, out, in_pct)


def check(text: str, facts: Facts) -> list[Problem]:
    """Every problem with ``text``; an empty list means it passed."""
    problems: list[Problem] = []
    tags = list(TAG_RE.finditer(text))
    tagged: dict[tuple[int, int], tuple[int, str]] = {}  # span -> (pos, SAN as written)
    for match in tags:
        san, pos = match.group(1), int(match.group(2))
        fen = facts.positions.get(pos)
        if fen is None:
            problems.append(Problem("unknown_position", f"{match.group(0)}: no position {pos}"))
            continue
        board = chess.Board(fen)
        try:
            move = board.parse_san(san)
        except ValueError:
            move = None
        if not move:
            problems.append(Problem("illegal_move", f"{san} is not legal in position {pos}"))
            continue
        tagged[match.span()] = (pos, board.san(move))

    tag_spans = [m.span() for m in tags]
    for match in ANY_TAG_RE.finditer(text):
        if match.span() not in tag_spans:
            problems.append(
                Problem("bad_tag", f"{match.group(0)} should look like [[move:SAN|pos:N]]")
            )
    untagged_text = ANY_TAG_RE.sub(" ", text)
    for match in UNTAGGED_RE.finditer(untagged_text):
        problems.append(
            Problem("untagged_move", f"{match.group(0)} is written without a [[move:...]] tag")
        )

    for match in PCT_RE.finditer(untagged_text):
        value = float(match.group(1))
        if not any(abs(value - known) <= PCT_TOLERANCE for known in facts.percentages):
            problems.append(
                Problem("unsupported_pct", f"{match.group(0)} doesn't match any tool result")
            )

    for pattern, theme in _MOTIF_RES:
        hit = pattern.search(untagged_text)
        if hit is None:
            continue
        if theme not in CLAIMABLE_THEMES:
            problems.append(
                Problem(
                    "unclaimable_motif", f"'{hit.group(0)}' names a tactic that can't be checked"
                )
            )
        elif theme not in facts.themes:
            problems.append(
                Problem("unreported_motif", f"'{hit.group(0)}': no tool reported {theme} this turn")
            )
        untagged_text = pattern.sub(" ", untagged_text)  # "back-rank mate" isn't also "mate"

    masked = ANY_TAG_RE.sub(lambda m: " " * len(m.group(0)), text)  # same offsets as text
    for sentence in SENTENCE_RE.finditer(masked):
        start, end = sentence.span()
        in_sentence = {span: value for span, value in tagged.items() if start <= span[0] < end}
        for pattern, known, code, what in (
            (ONLY_MOVE_RE, facts.only_moves, "only_move", "the only good move"),
            (BEST_MOVE_RE, facts.best_moves, "best_move", "the best move"),
        ):
            for phrase in pattern.finditer(masked, start, end):
                move = _nearest(phrase.span(), in_sentence)
                if move is None or move not in known:
                    said = text[start:end].strip()
                    problems.append(Problem(code, f"'{said}': the tools don't give it as {what}"))
    return problems


def _nearest(
    span: tuple[int, int], tags: dict[tuple[int, int], tuple[int, str]]
) -> tuple[int, str] | None:
    """The tagged move a phrase is about: the tag closest to it in the same sentence."""

    def distance(tag: tuple[int, int]) -> int:
        return span[0] - tag[1] if tag[1] <= span[0] else tag[0] - span[1]

    if not tags:
        return None
    return tags[min(tags, key=distance)]


def strip_tags(text: str) -> str:
    """``[[move:Nf5|pos:3]]`` -> ``Nf5``: for replaying old answers, whose pos ids are stale."""
    return TAG_RE.sub(lambda m: m.group(1), text)
