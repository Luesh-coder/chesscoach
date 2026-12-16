"""The story of a move, from its judgement and its line: pure, no engine.

``deep_analysis`` explains a good move the way a teacher would, but the words come from the
model. This module turns the numbers into facts the model can narrate and the claim checker can
verify:

* **material per ply**, from the mover's side and relative to before the move;
* the **payoff**: where the material comes back, or the mate (``find_payoff``);
* the **conversion**: the win% that tells the story. The engine's own line keeps win% nearly
  flat, so the swing shows against the alternatives: the move against the strongest other move,
  the defender's choices (accept or decline), and the end of the line;
* **key moments**: ordered facts with fixed wording, like the motif summaries.

Plies count from the move itself: ply 1 is the move, ply 2 the reply, and so on. The "mover" is
the player of ply 1, whichever colour that is.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import chess
import chess.engine

from app.tools.engine import winpct
from app.tools.features import SACRIFICE_MIN_POINTS, hanging_pieces, king_zone, side_balance
from app.tools.motifs import Motif

if TYPE_CHECKING:
    from app.tools.deep.line import EvaluatedLine
    from app.tools.engine.judge import Judgement

PayoffKind = Literal["mate", "promotion", "material_won", "material_regained"]
MomentKind = Literal["sacrifice", "threat", "only_move", "defence", "motif", "payoff", "long_term"]
_KIND_ORDER = {
    kind: i
    for i, kind in enumerate(
        ["sacrifice", "only_move", "threat", "defence", "motif", "payoff", "long_term"]
    )
}
AFTER_PAYOFF = 2  # plies kept after the payoff, to show that it holds
THREAT_MATTERS = winpct.INACCURACY  # ignoring the threat costs the defender this much win%


# Material and payoff


def material_track(board: chess.Board, moves: Sequence[chess.Move]) -> list[int]:
    """The mover's material balance after each move, relative to before ``moves[0]``."""
    mover = board.turn
    start = side_balance(board, mover)
    current = board.copy(stack=False)
    track = []
    for move in moves:
        current.push(move)
        track.append(side_balance(current, mover) - start)
    return track


@dataclass(frozen=True)
class Payoff:
    ply: int  # the mover's move that cashes in
    kind: PayoffKind
    material: int  # the mover's balance once it is secured, relative to before ply 1


def find_payoff(board: chess.Board, moves: Sequence[chess.Move]) -> Payoff | None:
    """The first of the mover's moves that mates, or after which the mover's material is back to
    where it started (or better) and secure: counting what the defender could still win by a
    capture, and still there after the reply. Getting material back needs a real investment
    first: a dip of at least ``SACRIFICE_MIN_POINTS``; without one, the mover must end up ahead.
    A mate within ``AFTER_PAYOFF`` plies of the material payoff is the payoff instead: the
    material was only on the way. None if the line ends before either."""
    mover = board.turn
    track = material_track(board, moves)
    current = board.copy(stack=False)
    invested = False
    found: Payoff | None = None
    for i, move in enumerate(moves):
        if found is not None and i + 1 > found.ply + AFTER_PAYOFF:
            break
        promotion = move.promotion is not None
        current.push(move)
        if current.turn == mover:  # the defender just moved
            invested = invested or track[i] <= -SACRIFICE_MIN_POINTS
            continue
        if current.is_checkmate():
            return Payoff(i + 1, "mate", track[i])
        if found is not None:
            continue
        exposed = max((h["loss"] for h in hanging_pieces(current, mover)), default=0)
        secure = track[i] - exposed
        held = track[i + 1] if i + 1 < len(track) else secure
        kept = min(secure, held)
        if kept >= 0 and (invested or kept > 0):
            if promotion:
                kind: PayoffKind = "promotion"
            else:
                kind = "material_won" if kept > 0 else "material_regained"
            found = Payoff(i + 1, kind, kept)
    return found


# The defender's options and the threat


@dataclass(frozen=True)
class Defence:
    move: chess.Move
    pv: list[chess.Move]  # starts with the move
    mover_win_pct: float  # for the player of ply 1
    accepts: bool | None  # takes the sacrificed material; None when nothing was sacrificed


def defences_from(judgement: Judgement, lines: Sequence[tuple[chess.engine.PovScore, list]]):
    """The defender's best replies (from a multipv search after the move), best first."""
    squares = set(judgement.sacrifice.squares) if judgement.sacrifice else set()
    after = judgement.after
    defences = []
    for score, pv in lines:
        reply = pv[0]
        accepts = None
        if judgement.sacrifice is not None:
            accepts = after.is_capture(reply) and reply.to_square in squares
        defences.append(
            Defence(
                move=reply,
                pv=list(pv),
                mover_win_pct=round(winpct.win_pct(score.pov(judgement.mover)), 1),
                accepts=accepts,
            )
        )
    return defences


@dataclass(frozen=True)
class Threat:
    """What the mover would play if the defender passed after the move."""

    board: chess.Board  # the position after the move, with the mover to move again
    move: chess.Move
    pv: list[chess.Move]
    mover_win_pct: float


# The story


@dataclass(frozen=True)
class Conversion:
    with_move: float  # the mover's win% after the move (as evaluate_move reports it)
    without_move: float | None  # after the strongest other move
    if_accepted: float | None  # after the best reply that takes the sacrifice
    if_declined: float | None  # after the best reply that doesn't
    end_of_line: float
    material_low: int  # the mover's lowest balance along the line, relative to before the move
    material_end: int


@dataclass(frozen=True)
class KeyMoment:
    ply: int
    kind: MomentKind
    by: chess.Color
    summary: str


@dataclass(frozen=True)
class Story:
    material: list[int]  # per ply, as material_track
    conversion: Conversion
    payoff: Payoff | None
    key_moments: list[KeyMoment]
    defender_king: dict[str, dict]  # king zones: before, after_reply, end_of_line


def tell(
    judgement: Judgement,
    defences: Sequence[Defence],
    threat: Threat | None,
    line: EvaluatedLine,
    motifs: Sequence[Motif],
) -> Story:
    mover, defender = judgement.mover, not judgement.mover
    root = judgement.board
    moves = [p.move for p in line.plies]
    material = material_track(root, moves)
    payoff = find_payoff(root, moves)
    first_san = root.san(judgement.move)
    mover_name, defender_name = _color(mover), _color(defender)

    accepting = [d.mover_win_pct for d in defences if d.accepts]
    declining = [d.mover_win_pct for d in defences if d.accepts is False]
    alternative = judgement.alternative
    conversion = Conversion(
        with_move=judgement.mover_win_pct_after,
        without_move=alternative.mover_win_pct if alternative else None,
        if_accepted=min(accepting) if accepting else None,
        if_declined=min(declining) if declining else None,
        end_of_line=line.plies[-1].mover_win_pct,
        material_low=min([0, *material]),
        material_end=material[-1],
    )

    moments: list[KeyMoment] = []

    def add(ply: int, kind: MomentKind, by: chess.Color, summary: str) -> None:
        moments.append(KeyMoment(ply, kind, by, summary))

    after = judgement.after
    if judgement.sacrifice is not None:
        square = judgement.sacrifice.squares[0]
        add(
            1,
            "sacrifice",
            mover,
            f"{first_san} gives up the {_piece(after, square)} on {chess.square_name(square)} "
            f"({judgement.sacrifice.points} points net)",
        )
    for ply in line.plies:
        if ply.board.turn != mover or not ply.only_move or ply.alternative is None:
            continue
        san = ply.board.san(ply.move)
        add(
            ply.ply,
            "only_move",
            mover,
            f"{san} is the only good move: the next best, "
            f"{ply.board.san(ply.alternative.move)}, scores {_pct(ply.alternative.mover_win_pct)} "
            f"for {mover_name} against {_pct(ply.best_win_pct)}",
        )
    if threat is not None and threat.mover_win_pct - judgement.mover_win_pct_after >= (
        THREAT_MATTERS
    ):
        add(
            1,
            "threat",
            mover,
            f"{first_san} threatens {threat.board.san(threat.move)}: if {defender_name} ignores "
            f"it, {mover_name} is at {_pct(threat.mover_win_pct)}",
        )
    if defences:
        add(2, "defence", defender, _defence_summary(after, defences, mover_name, defender_name))
    for motif in motifs:
        if motif.theme == "mate" or (motif.theme == "sacrifice" and motif.ply == 1):
            continue
        add(motif.ply, "motif", motif.by, motif.summary)

    final = line.plies[-1].after
    if payoff is not None:
        board = line.plies[payoff.ply - 1].board
        san = board.san(moves[payoff.ply - 1])
        add(payoff.ply, "payoff", mover, _payoff_summary(payoff, san, mover_name, first_san))
    elif material[-1] < 0 and not final.is_game_over():
        add(
            len(moves),
            "long_term",
            mover,
            _long_term_summary(root, line, material[-1], mover_name, defender),
        )

    moments.sort(key=lambda m: (m.ply, _KIND_ORDER[m.kind]))
    after_reply = line.plies[1].after if len(line.plies) > 1 else after
    return Story(
        material=material,
        conversion=conversion,
        payoff=payoff,
        key_moments=moments,
        defender_king={
            "before": king_zone(root, defender),
            "after_reply": king_zone(after_reply, defender),
            "end_of_line": king_zone(final, defender),
        },
    )


def _defence_summary(
    after: chess.Board, defences: Sequence[Defence], mover_name: str, defender_name: str
) -> str:
    best = defences[0]
    san, win = after.san(best.move), _pct(best.mover_win_pct)
    if best.accepts is None:
        return f"{defender_name}'s best reply is {san}, leaving {mover_name} at {win}"
    verb = "takes the sacrifice" if best.accepts else "declines the sacrifice"
    text = f"{defender_name}'s best reply, {san}, {verb}: {mover_name} is at {win}"
    other = next((d for d in defences[1:] if d.accepts is not best.accepts), None)
    if other is not None:
        how = "Taking it with" if other.accepts else "Declining with"
        text += (
            f". {how} {after.san(other.move)} leaves {mover_name} at {_pct(other.mover_win_pct)}"
        )
    return text


def _payoff_summary(payoff: Payoff, san: str, mover_name: str, first_san: str) -> str:
    if payoff.kind == "mate":
        return f"{san} is checkmate"
    balance = f"{payoff.material:+d}" if payoff.material else "level"
    since = f"compared with before {first_san}"
    if payoff.kind == "promotion":
        return f"{san} promotes: {mover_name} is {balance} in material {since}"
    if payoff.kind == "material_regained":
        return f"{san} wins the material back: {mover_name} is level {since}"
    return f"{san} wins material: {mover_name} is {balance} {since}"


def _long_term_summary(
    root: chess.Board, line: EvaluatedLine, material_end: int, mover_name: str, defender: bool
) -> str:
    final = line.plies[-1]
    text = (
        f"At the end of the line {mover_name} is still {-material_end} points down but at "
        f"{_pct(final.mover_win_pct)}: the engine values the position over the material"
    )
    before = king_zone(root, defender)
    now = king_zone(final.after, defender)
    lost = len(before["shield_pawns"]) - len(now["shield_pawns"])
    if lost > 0:
        text += (
            f". {_color(defender)}'s king has {len(now['shield_pawns'])} shield pawns left "
            f"(it had {len(before['shield_pawns'])})"
        )
    return text


def _color(color: chess.Color) -> str:
    return "White" if color == chess.WHITE else "Black"


def _piece(board: chess.Board, square: chess.Square) -> str:
    piece_type = board.piece_type_at(square)
    assert piece_type is not None
    return chess.piece_name(piece_type)


def _pct(value: float) -> str:
    return f"{value:g}%"
