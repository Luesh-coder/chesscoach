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
``best_move``        "best move" said of a move the tools didn't give as the best. "The next
                     best move" and "the second-best move" mean an alternative: not a claim.

Lines are checked separately (``Facts.supports_line``): a line of moves the coach shows the
player must follow an engine line a tool returned this turn from the same position.
``unsupported_line`` is reported by the answer's caller, which knows where the line came from.

Which move a claim is about:

1. the tagged move nearest to it in the same clause (clauses end at , : ; and dashes);
2. else, when the text has a ``subject`` (each part of a narration is about one move) and the
   claim reads "it/this is the only move" or "... the best move", that subject. Not for
   "forced", "only reply", "Black's only move" or a negated claim ("it isn't the only move"):
   those stay with rule 3;
3. else the tagged move nearest to it in the same sentence.

A claim with no move to be about can't be checked, so it fails.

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
# "The next best move" and "the second-best move" are alternatives, not claims.
BEST_MOVE_RE = re.compile(
    r"\b(?:the )?(?<!next )(?<!next-)(?<!second )(?<!second-)(?<!third )best move\b",
    re.IGNORECASE,
)
# Clauses within a sentence: a claim is first matched with a move tagged in its own clause.
CLAUSE_RE = re.compile(r"[^,:;–—]+")
# "It is the only move", "this was the best move": a claim whose subject is a pronoun, so it can
# stand for the move the text is about. Run on the clause up to the end of the claim's phrase;
# a negation between the pronoun and the phrase rules it out.
SUBJECT_CLAIM_RE = re.compile(
    r"\b(?:it|this)\b(?:(?!\bnot\b|n't\b|\bnever\b)[^,:;–—])*?"
    r"\bthe (?:only (?:good |real |winning )?|best )move$",
    re.IGNORECASE,
)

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
    lines: set[tuple[int, tuple[str, ...]]] = field(default_factory=set)  # (pos, SAN line)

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

    def supports_line(self, pos: int, moves: Iterable[str]) -> bool:
        """Whether ``moves``, played from position ``pos``, follow the start of an engine line
        a tool returned from there. SAN is compared as python-chess writes it, so "Nxe5" and
        "Nxe5+" are the same move."""
        line = canonical_line(self.positions.get(pos), moves)
        if not line:
            return False
        return any(
            known_pos == pos and known[: len(line)] == line for known_pos, known in self.lines
        )

    def _add_line(self, pos: int | None, moves: Any) -> None:
        if pos is None or not isinstance(moves, list) or not moves:
            return
        line = canonical_line(self.positions.get(pos), moves)
        if line:
            self.lines.add((pos, line))

    def _collect_lines(self, output: dict[str, Any]) -> None:
        position = _pos(output.get("position"))
        after = _pos(output.get("position_after"))
        # analyze_position: each line's moves, starting with its first move.
        for line in output.get("lines") or []:
            if isinstance(line, dict):
                self._add_line(position, line.get("pv"))
        # evaluate_move: the best line, the strongest other move's line, and the move played
        # followed by its refutation.
        self._add_line(position, output.get("best_line"))
        verdict = output.get("verdict") if isinstance(output.get("verdict"), dict) else output
        for holder in (output, verdict):
            alternative = holder.get("alternative")
            if isinstance(alternative, dict):
                self._add_line(position, alternative.get("line"))
        refutation = output.get("refutation")
        if isinstance(refutation, list) and isinstance(output.get("move"), str):
            self._add_line(position, [output["move"], *refutation])
            self._add_line(after, refutation)
        # deep_analysis: the defender's options after the move, and the line from each ply.
        for defence in output.get("defences") or []:
            if isinstance(defence, dict):
                self._add_line(after, defence.get("line"))
        plies = [p for p in output.get("line") or [] if isinstance(p, dict)]
        moves = [p.get("move") for p in plies]
        if all(isinstance(m, str) for m in moves):
            for k, ply in enumerate(plies):
                self._add_line(_pos(ply.get("position")), moves[k:])

    def _collect_moves(self, output: dict[str, Any]) -> None:
        self._collect_lines(output)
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


def canonical_line(fen: str | None, moves: Iterable[Any]) -> tuple[str, ...]:
    """``moves`` played from ``fen``, in python-chess's SAN; empty if any isn't legal there."""
    if fen is None:
        return ()
    board = chess.Board(fen)
    out = []
    for san in moves:
        if not isinstance(san, str):
            return ()
        try:
            move = board.parse_san(san)
        except ValueError:
            return ()
        out.append(board.san(move))
        board.push(move)
    return tuple(out)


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


def check(text: str, facts: Facts, subject: tuple[int, str] | None = None) -> list[Problem]:
    """Every problem with ``text``; an empty list means it passed.

    ``subject`` is the move the text is about, as (pos, SAN), when it is about one: a pronoun
    claim with no move tagged in its clause is taken to be about it (see the module doc)."""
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
                move = _claimed_move(masked, (start, end), phrase.span(), in_sentence, subject)
                if move is None or move not in known:
                    said = text[start:end].strip()
                    problems.append(Problem(code, f"'{said}': the tools don't give it as {what}"))
    return problems


def _claimed_move(
    masked: str,
    sentence: tuple[int, int],
    phrase: tuple[int, int],
    in_sentence: dict[tuple[int, int], tuple[int, str]],
    subject: tuple[int, str] | None,
) -> tuple[int, str] | None:
    """The move a claim is about (rules 1-3 in the module doc)."""
    clause = next(
        (
            c.span()
            for c in CLAUSE_RE.finditer(masked, *sentence)
            if c.start() <= phrase[0] < c.end()
        ),
        phrase,
    )
    in_clause = {span: v for span, v in in_sentence.items() if clause[0] <= span[0] < clause[1]}
    if in_clause:
        return _nearest(phrase, in_clause)
    if subject is not None and SUBJECT_CLAIM_RE.search(masked[clause[0] : phrase[1]]):
        return subject
    return _nearest(phrase, in_sentence)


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
