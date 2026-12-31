"""A finished game's review: grades and a game Elo for both sides, and the player's mistakes with
the moves that were better.

Everything comes from what rating the moves already stored (``GameMove.evaluation``, the output of
evaluate_move): no engine search and no LLM, so a review is instant. Moves without a rating are
skipped and counted in ``unrated``.

* **Accuracy** of a move, 0 to 100, is Lichess's formula on the win% the move gave up; a side's
  accuracy is the average over its moves.
* **Opening** is the accuracy of a side's moves in the opening: the first ``OPENING_PLIES``, or
  until few pieces are left. **Endgame**: from the first position with ``ENDGAME_PIECES`` or fewer.
  **Moves**: the whole game.
* **Tactics** is the share of tactical chances taken: found, against missed and allowed. A chance
  is an engine line that mates or wins material within the side's next two moves, not counting
  what the move before the line took (so a recapture isn't one). It is found by a move that keeps
  the win% it was worth, missed by one that doesn't, and allowed by a bad move that hands the
  other side one. Once a game is decided, only what is given away counts.
* **Game Elo**: see ``games.strength``.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from statistics import fmean
from typing import Any, Literal

import chess

from app.games.lines import line_out
from app.games.openings import Opening, find_opening
from app.games.play import GameView
from app.games.strength import EASY_PLIES, counted_loss, game_elo, is_decided
from app.models import Game, GameMove
from app.tools.deep.story import Payoff, find_payoff
from app.tools.engine import winpct
from app.tools.features import value
from app.tools.motifs import CLAIMABLE_THEMES, detect

OPENING_PLIES = 24
OPENING_PIECES = 10  # knights, bishops, rooks and queens on the board, both sides together
ENDGAME_PIECES = 6
TACTIC_POINTS = 1
TACTIC_PLIES = 3  # the win comes by the side's second move
MAX_MATE = 5  # a longer mate is good play rather than a tactic
MIN_PHASE_MOVES = 3
MIN_TACTICS = 3
MAX_HIGHLIGHTS = 3
HIGHLIGHT_GAP = winpct.INACCURACY  # the next best move would have been a slip

ACCURACY_GRADES = ((95, "A"), (88, "B"), (80, "C"), (70, "D"))
TACTICS_GRADES = ((85, "A"), (70, "B"), (50, "C"), (30, "D"))  # half is about usual

Tactic = Literal["found", "missed", "allowed"]

# How a note names a tactic. Only themes the claim checker trusts.
_THEME_WORDS = {
    "skewer": "a skewer",
    "discoveredCheck": "a discovered check",
    "doubleCheck": "a double check",
}
assert set(_THEME_WORDS) <= CLAIMABLE_THEMES


def move_accuracy(drop: float) -> float:
    """0 to 100, from the win% a move gave up (Lichess's formula, lichess.org/page/accuracy)."""
    return max(0.0, min(100.0, 103.1668 * math.exp(-0.04354 * drop) - 3.1669))


def letter(score: float, scale: Sequence[tuple[int, str]]) -> str:
    return next((grade for bound, grade in scale if score >= bound), "F")


# The moves, with their judgements


@dataclass(frozen=True)
class Judged:
    """A rated move with the positions around it."""

    row: GameMove
    before: chess.Board
    after: chess.Board
    evaluation: dict[str, Any]
    taken_before: int  # what the move before this one captured, in points

    @property
    def ply(self) -> int:
        return self.row.ply

    @property
    def move(self) -> chess.Move:
        return chess.Move.from_uci(self.row.uci)

    @property
    def drop(self) -> float:
        return self.evaluation["win_pct_drop"]

    @property
    def label(self) -> str:
        dots = "." if self.before.turn == chess.WHITE else "..."
        return f"{self.before.fullmove_number}{dots} {self.row.san}"


def _captured(board: chess.Board, move: chess.Move) -> chess.PieceType | None:
    if board.is_en_passant(move):
        return chess.PAWN
    return board.piece_type_at(move.to_square)


def _moves(board: chess.Board, line: Sequence[str]) -> list[chess.Move]:
    current, moves = board.copy(stack=False), []
    for san in line:
        moves.append(current.push_san(san))
    return moves


def _pieces(board: chess.Board) -> int:
    return chess.popcount(board.occupied & ~board.pawns & ~board.kings)


# Tactics


@dataclass(frozen=True)
class Win:
    """What a line gets the side that starts it."""

    points: int  # material, against before the move that came before the line
    mate_in: int | None
    payoff: Payoff | None

    def beats(self, other: Win | None) -> bool:
        if other is None:
            return True
        if other.mate_in is not None:
            return False
        return self.mate_in is not None or self.points > other.points


def _win(
    board: chess.Board, moves: Sequence[chess.Move], taken_before: int, mate: int | None
) -> Win | None:
    """The mate or material ``moves`` win for the side to move in ``board``, if any. ``mate`` is
    the engine's mate score for that side, for mates longer than the stored line."""
    payoff = find_payoff(board, moves)
    if payoff is not None and payoff.kind == "mate":
        return Win(0, (payoff.ply + 1) // 2, payoff)
    if mate is not None and 0 < mate <= MAX_MATE:
        return Win(0, mate, None)
    if payoff is None or payoff.ply > TACTIC_PLIES:
        return None
    points = payoff.material - taken_before
    return Win(points, None, payoff) if points >= TACTIC_POINTS else None


def _mate_for(evaluation: dict[str, Any], color: chess.Color) -> int | None:
    """Moves to mate, positive when ``color`` mates."""
    mate = evaluation["mate"]
    return None if mate is None else mate if color == chess.WHITE else -mate


def best_win(judged: Judged) -> Win | None:
    """What the engine's best move won."""
    e, board = judged.evaluation, judged.before
    mate = _mate_for(e["eval_before"], board.turn)
    return _win(board, _moves(board, e["best_line"]), judged.taken_before, mate)


def reply_win(judged: Judged) -> Win | None:
    """What a bad move let the other side win."""
    e, after = judged.evaluation, judged.after
    refutation = e["refutation"]
    if not refutation:
        return None
    taken = _captured(judged.before, judged.move)
    mate = _mate_for(e["eval_after"], after.turn)
    return _win(after, _moves(after, refutation), value(taken) if taken else 0, mate)


def missed_win(judged: Judged) -> Win | None:
    """What the best move won and the move played didn't."""
    if (best := best_win(judged)) is None:
        return None
    e = judged.evaluation
    played = [judged.move, *_moves(judged.after, e["refutation"] or [])]
    mate = _mate_for(e["eval_after"], judged.before.turn)
    return best if best.beats(_win(judged.before, played, judged.taken_before, mate)) else None


def tactic(judged: Judged) -> Tactic | None:
    """What this move did with a tactical chance, if there was one. One move is one chance."""
    e = judged.evaluation
    if judged.drop < winpct.INACCURACY and not e["missed_mate"]:
        choice = e["alternative"] is not None and not is_decided(e["mover_win_pct_before"])
        return "found" if choice and best_win(judged) is not None else None
    if missed_win(judged) is not None:
        return "missed"
    return "allowed" if reply_win(judged) is not None else None


# Notes on a mistake, in the engine's words


def _describe_material(board: chess.Board, moves: Sequence[chess.Move]) -> str:
    """What the side to move gets along ``moves``, less what it gives: "wins a rook for a
    bishop"."""
    mover, current = board.turn, board.copy(stack=False)
    won: Counter[int] = Counter()
    given: Counter[int] = Counter()
    promoted = False
    for move in moves:
        side = won if current.turn == mover else given
        if (taken := _captured(current, move)) is not None:
            side[taken] += 1
        promoted = promoted or (move.promotion is not None and current.turn == mover)
        current.push(move)
    same = won & given
    won, given = won - same, given - same
    # A bishop for a knight is an even trade too.
    minor = min(won[chess.KNIGHT] + won[chess.BISHOP], given[chess.KNIGHT] + given[chess.BISHOP])
    for side in (won, given):
        left = minor
        for piece in (chess.KNIGHT, chess.BISHOP):
            swapped = min(left, side[piece])
            side[piece] -= swapped
            left -= swapped
    gains, losses = _names(won), _names(given)
    if promoted:
        return f"wins {gains} and promotes" if gains else "promotes a pawn"
    if not gains:
        return "wins material"
    return f"wins {gains} for {losses}" if losses else f"wins {gains}"


def _names(pieces: Counter[int]) -> str:
    words = []
    for piece in sorted(pieces, reverse=True):
        count, name = pieces[piece], chess.piece_name(piece)
        if count == 1:
            words.append(f"a {name}")
        elif count > 1:
            words.append(f"{['two', 'three', 'four'][min(count, 4) - 2]} {name}s")
    if len(words) > 1:
        words = [", ".join(words[:-1]), words[-1]]
    return " and ".join(words)


def _describe_win(board: chess.Board, moves: Sequence[chess.Move], win: Win) -> str:
    """ "wins a knight with a skewer", "leads to mate in 2"."""
    if win.mate_in is not None:
        return "is checkmate" if win.mate_in == 1 else f"leads to mate in {win.mate_in}"
    assert win.payoff is not None
    # With the reply to the payoff, which may take something back.
    text = _describe_material(board, moves[: win.payoff.ply + 1])
    for motif in detect(board, moves[: win.payoff.ply + 1]):
        if motif.by == board.turn and motif.ply <= win.payoff.ply and motif.theme in _THEME_WORDS:
            return f"{text} with {_THEME_WORDS[motif.theme]}"
    return text


# The review


@dataclass(frozen=True)
class Review:
    game: Game
    opening: Opening | None
    unrated: int
    sides: dict[str, dict[str, Any]]  # "user" and "other"
    moments: list[dict[str, Any]]  # the player's inaccuracies, mistakes and blunders
    highlights: list[dict[str, Any]]  # the player's best finds, for the coach's summary
    # Positions the notes and the summary cite, by id, and the evaluate_move outputs they come
    # from, renumbered to those ids: what the claim checker checks the summary against.
    positions: dict[int, str]
    outputs: list[dict[str, Any]]
    judged: dict[int, Judged] = field(repr=False)  # every rated move, by ply

    def as_dict(self) -> dict[str, Any]:
        return {
            "result": self.game.result,
            "termination": self.game.termination,
            "unrated": self.unrated,
            "opening": None
            if self.opening is None
            else {"eco": self.opening.eco, "name": self.opening.name},
            "user": self.sides["user"],
            "other": self.sides["other"],
            "moments": self.moments,
            "positions": {str(pos): fen for pos, fen in self.positions.items()},
        }


def _grade(
    moves: list[Judged], scale: Sequence[tuple[int, str]], fewest: int, none: str
) -> dict[str, Any]:
    if not moves:
        return {"grade": None, "score": None, "reason": none}
    if len(moves) < fewest:
        return {"grade": None, "score": None, "reason": "too_few_moves"}
    score = round(fmean(move_accuracy(j.drop) for j in moves))
    return {"grade": letter(score, scale), "score": score, "reason": None}


def _tactics_grade(moves: list[Judged]) -> dict[str, Any]:
    counts = Counter(kind for j in moves if (kind := tactic(j)) is not None)
    total = counts.total()
    out: dict[str, Any] = {kind: counts[kind] for kind in ("found", "missed", "allowed")}
    if total < MIN_TACTICS:
        return {"grade": None, "score": None, "reason": "too_few_chances", **out}
    score = round(100 * counts["found"] / total)
    return {"grade": letter(score, TACTICS_GRADES), "score": score, "reason": None, **out}


def _side(
    moves: list[Judged], opening_end: int | None, endgame_start: int | None
) -> dict[str, Any]:
    opening = [j for j in moves if opening_end is not None and j.ply < opening_end]
    endgame = [j for j in moves if endgame_start is not None and j.ply >= endgame_start]
    # Only a game from the start position has the easy first moves.
    easy = EASY_PLIES if opening_end is not None else 0
    losses = [
        loss
        for j in moves
        if j.ply > easy
        and (
            loss := counted_loss(
                j.evaluation["mover_win_pct_before"],
                j.drop,
                forced=j.evaluation["alternative"] is None,
            )
        )
        is not None
    ]
    no_opening = "custom_start" if opening_end is None else "no_moves"
    return {
        "elo": game_elo(losses).as_dict(),
        "accuracy": round(fmean(move_accuracy(j.drop) for j in moves), 1) if moves else None,
        "grades": {
            "opening": _grade(opening, ACCURACY_GRADES, MIN_PHASE_MOVES, no_opening),
            "tactics": _tactics_grade(moves),
            "moves": _grade(moves, ACCURACY_GRADES, 1, "no_moves"),
            "endgame": _grade(endgame, ACCURACY_GRADES, MIN_PHASE_MOVES, "not_reached"),
        },
    }


def _phases(view: GameView, boards: list[chess.Board]) -> tuple[int | None, int | None]:
    """The ply the opening ends before (None: the game started from another position), and the
    first ply of the endgame (None: not reached). ``boards[i]`` is the position before ply i+1."""
    opening_end = None
    if view.game.start_fen == chess.STARTING_FEN:
        thin = (ply for ply, b in enumerate(boards, 1) if _pieces(b) <= OPENING_PIECES)
        opening_end = min(OPENING_PLIES + 1, next(thin, OPENING_PLIES + 1))
    endgame = next((ply for ply, b in enumerate(boards, 1) if _pieces(b) <= ENDGAME_PIECES), None)
    return opening_end, endgame


class _Numbering:
    """Gives the positions around each cited move their ids."""

    def __init__(self) -> None:
        self.positions: dict[int, str] = {}
        self.outputs: list[dict[str, Any]] = []

    def cite(self, judged: Judged) -> tuple[int, int]:
        pos = len(self.positions) + 1
        self.positions[pos], self.positions[pos + 1] = judged.before.fen(), judged.after.fen()
        e = judged.evaluation
        self.outputs.append(
            e
            | {
                "position": {**e["position"], "pos": pos},
                "position_after": {**e["position_after"], "pos": pos + 1},
            }
        )
        return pos, pos + 1


def _moment(judged: Judged, pos: int, after_pos: int, user_color: str) -> dict[str, Any]:
    e, before, after = judged.evaluation, judged.before, judged.after
    best_moves = _moves(before, e["best_line"])
    refutation: list[str] = e["refutation"] or []
    better, punished = missed_win(judged), reply_win(judged)

    best_tag = f"[[move:{e['best_move']}|pos:{pos}]]"
    better_notes = [""] * len(best_moves)
    if better is not None:
        what = _describe_win(before, best_moves, better)
        note = f"{best_tag} {what}."
        if better.payoff is not None and better.payoff.kind != "mate":
            better_notes[better.payoff.ply - 1] = f"The point of the line: it {what}."
    else:
        note = f"{best_tag} was stronger."
    if punished is not None:
        what = _describe_win(after, _moves(after, refutation), punished)
        note += f" After your move, [[move:{refutation[0]}|pos:{after_pos}]] {what}."

    return {
        "ply": judged.ply,
        "pos": pos,
        "label": judged.label,
        "classification": e["classification"],
        "tactic": tactic(judged),
        "note": note,
        "fen": before.fen(),
        "played": {"san": judged.row.san, "uci": judged.row.uci},
        "best": {"san": e["best_move"], "uci": best_moves[0].uci()},
        "win_pct_before": e["mover_win_pct_before"],
        "win_pct_after": e["mover_win_pct_after"],
        "better_line": line_out(before.fen(), e["best_line"], better_notes, user_color),
        "punish_line": line_out(
            before.fen(), [judged.row.san, *refutation], [""] * (len(refutation) + 1), user_color
        )
        if refutation
        else None,
    }


def _highlights(moves: list[Judged]) -> list[Judged]:
    """The player's best finds: brilliant moves first, then tactics found, by how much better
    they were than any other move."""

    def gap(j: Judged) -> float:
        other = j.evaluation["alternative"]
        return j.evaluation["mover_win_pct_after"] - other["mover_win_pct"] if other else 0.0

    brilliant = [j for j in moves if j.evaluation["classification"] == "brilliant"]
    found = [
        j for j in moves if j not in brilliant and tactic(j) == "found" and gap(j) >= HIGHLIGHT_GAP
    ]
    chosen = sorted(brilliant, key=gap, reverse=True) + sorted(found, key=gap, reverse=True)
    return chosen[:MAX_HIGHLIGHTS]


def build_review(view: GameView) -> Review:
    board = chess.Board(view.game.start_fen)
    boards, judged, unrated = [board.copy(stack=False)], [], 0
    taken_before = 0
    for row in view.moves:
        before, move = boards[-1], chess.Move.from_uci(row.uci)
        after = before.copy(stack=False)
        after.push(move)
        boards.append(after)
        if row.classification is None or not row.evaluation:
            unrated += 1
        else:
            judged.append(Judged(row, before, after, row.evaluation, taken_before))
        taken = _captured(before, move)
        taken_before = value(taken) if taken else 0

    opening_end, endgame_start = _phases(view, boards[:-1])
    user = [j for j in judged if j.row.by == "user"]
    other = [j for j in judged if j.row.by != "user"]
    numbering = _Numbering()
    moments = [
        _moment(j, *numbering.cite(j), view.game.user_color)
        for j in user
        if j.evaluation["classification"] in winpct.BAD_MOVES
    ]
    highlights = []
    for j in _highlights(user):
        pos, _ = numbering.cite(j)
        line = _moves(j.before, j.evaluation["best_line"])
        win = best_win(j) if j.evaluation["is_best"] else None
        did = _describe_win(j.before, line, win) if win else ""
        highlights.append(
            {
                "move": j.row.san,
                "pos": pos,
                "number": j.label,
                "classification": j.evaluation["classification"],
                "what_it_did": did,
                "win_pct_after": j.evaluation["mover_win_pct_after"],
                "win_pct_of_next_best": (j.evaluation["alternative"] or {}).get("mover_win_pct"),
            }
        )
    return Review(
        game=view.game,
        opening=find_opening(boards),
        unrated=unrated,
        sides={
            "user": _side(user, opening_end, endgame_start),
            "other": _side(other, opening_end, endgame_start),
        },
        moments=moments,
        highlights=highlights,
        positions=numbering.positions,
        outputs=numbering.outputs,
        judged={j.ply: j for j in judged},
    )
