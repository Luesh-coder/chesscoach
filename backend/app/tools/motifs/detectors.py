"""Tactical motif detectors, written for this project (not derived from lichess-puzzler).

``detect(board, moves)`` replays a line and reports the motifs each move creates, plus mate
patterns at the end of the line. Theme names are Lichess puzzle theme keys, so puzzles, motifs
and the skill graph share one vocabulary. Definitions (S is the side that just moved):

* fork: the moved piece attacks two or more targets (the king, or pieces it could win by
  capturing), and the opponent can't capture it without losing material.
* pin / skewer: S creates a pin or skewer (see ``features.line_attacks``) whose attacker can't be
  captured without loss, and whose piece in front is the king or a piece S can win by taking it;
  a move that attacks or captures a piece S already pins is also a pin.
* discoveredAttack / discoveredCheck: one of S's line pieces, other than the one that moved,
  newly attacks a target (a winnable piece, or the king for discoveredCheck).
* doubleCheck: two pieces give check.
* hangingPiece: S captures a knight, bishop, rook or queen for nothing (the exchange value
  equals the piece's value). Recaptures on the square just captured on don't count.
* sacrifice: S gives up at least 2 points net, and the opponent's reply takes it without S
  winning it straight back (``features.find_sacrifice`` with ``accepted``). An offer the
  opponent declines isn't a sacrifice here, as in Lichess's tag; the brilliant-move label
  counts it.
* mate, mateInN (N <= 5): the line ends in checkmate; N is the mating side's number of moves.
* backRankMate: mate on the king's back rank by a rook or queen on that rank, with the
  squares in front of the king filled by its own pieces.
* smotheredMate: mate by a knight, with every square around the king filled by its own pieces.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import chess

from app.tools.features import (
    as_side,
    capture_gain,
    find_sacrifice,
    line_attacks,
    rank,
    see,
    value,
)

MAX_MATE_IN = 5  # Lichess's mateIn5 means mate in 5 or more

MOVE_THEMES = (
    "fork",
    "pin",
    "skewer",
    "discoveredAttack",
    "discoveredCheck",
    "doubleCheck",
    "hangingPiece",
    "sacrifice",
)
MATE_THEMES = (
    "mate",
    *(f"mateIn{n}" for n in range(1, MAX_MATE_IN + 1)),
    "backRankMate",
    "smotheredMate",
)
DETECTED_THEMES = frozenset(MOVE_THEMES + MATE_THEMES)


@dataclass(frozen=True)
class Motif:
    theme: str
    ply: int  # 1-based index of the move in the line
    move: str  # SAN, in the position before the move
    by: chess.Color
    squares: dict[str, str | list[str]] = field(default_factory=dict)
    summary: str = ""


@dataclass(frozen=True)
class Step:
    """One move of a line, with the positions around it."""

    ply: int
    before: chess.Board
    move: chess.Move
    after: chess.Board
    san: str
    previous: chess.Move | None  # the move before this one in the line, if any
    following: tuple[chess.Move, ...] = ()  # up to two moves after this one in the line

    @property
    def mover(self) -> chess.Color:
        return self.before.turn


def detect(board: chess.Board, moves: Sequence[chess.Move]) -> list[Motif]:
    """Motifs in the line ``moves`` played from ``board``. The moves must be legal."""
    motifs: list[Motif] = []
    current = board.copy(stack=False)
    previous: chess.Move | None = None
    for ply, move in enumerate(moves, start=1):
        before = current.copy(stack=False)
        san = current.san(move)
        current.push(move)
        following = tuple(moves[ply : ply + 2])
        step = Step(ply, before, move, current.copy(stack=False), san, previous, following)
        for detector in MOVE_DETECTORS:
            motifs.extend(detector(step))
        previous = move
    if moves and current.is_checkmate():
        motifs.extend(_mates(board, moves, current))
    return motifs


# Helpers


def _name(board: chess.Board, square: chess.Square) -> str:
    piece_type = board.piece_type_at(square)
    assert piece_type is not None
    return chess.piece_name(piece_type)


def _describe(board: chess.Board, square: chess.Square) -> str:
    return f"the {_name(board, square)} on {chess.square_name(square)}"


def _wins_material(board: chess.Board, attacker: chess.Square, target: chess.Square) -> bool:
    """Could the owner of ``attacker`` win material by capturing on ``target`` right now?"""
    piece = board.piece_at(attacker)
    assert piece is not None
    side_board = as_side(board, piece.color)
    promotion = (
        chess.QUEEN
        if piece.piece_type == chess.PAWN and chess.square_rank(target) in (0, 7)
        else None
    )
    capture = chess.Move(attacker, target, promotion=promotion)
    return side_board.is_legal(capture) and see(side_board, capture) > 0


def _is_target(board: chess.Board, attacker: chess.Square, target: chess.Square) -> bool:
    """The king, or a piece (not a pawn) that ``attacker`` could win by taking it."""
    piece_type = board.piece_type_at(target)
    if piece_type == chess.KING:
        return True
    return piece_type not in (None, chess.PAWN) and _wins_material(board, attacker, target)


def _is_safe(after: chess.Board, square: chess.Square) -> bool:
    """The side to move can't capture on ``square`` without losing material."""
    return all(see(after, m) < 0 for m in after.generate_legal_captures() if m.to_square == square)


def _sorted_targets(board: chess.Board, squares: list[chess.Square]) -> list[chess.Square]:
    return sorted(squares, key=lambda sq: -rank(board.piece_type_at(sq) or chess.PAWN))


# Move detectors


def _fork(step: Step) -> list[Motif]:
    after, origin = step.after, step.move.to_square
    if after.is_checkmate():
        return []  # the mate is the point, not what else the piece attacks
    enemies = after.occupied_co[not step.mover]
    targets = [
        sq
        for sq in chess.SquareSet(after.attacks_mask(origin) & enemies)
        if _is_target(after, origin, sq)
    ]
    if len(targets) < 2 or not _is_safe(after, origin):
        return []
    targets = _sorted_targets(after, targets)
    named = " and ".join(_describe(after, sq) for sq in targets)
    return [
        Motif(
            "fork",
            step.ply,
            step.san,
            step.mover,
            {
                "piece": chess.square_name(origin),
                "targets": [chess.square_name(t) for t in targets],
            },
            f"{step.san}: {_describe(after, origin)} attacks {named}",
        )
    ]


def _line_key(line: dict) -> tuple:
    return (line["kind"], line["by"]["square"], line["front"]["square"], line["behind"]["square"])


def _pins_and_skewers(step: Step) -> list[Motif]:
    """Three ways a move uses a line attack.

    1. It creates a pin or skewer that wins material: the piece in front (not a pawn) is the
       king or can be won, and for a skewer the piece behind is worth taking.
    2. It attacks a piece the mover already pins, with something worth less than that piece.
    3. It works only because the piece that would take on its square is pinned to its king.
    """
    before, after, mover = step.before, step.after, step.mover
    motifs = []
    if not after.is_checkmate():  # in a mate, only case 3 is part of the point
        before_lines = line_attacks(before, mover)
        after_lines = line_attacks(after, mover)
        known = {_line_key(line) for line in before_lines}
        standing = {_line_key(line) for line in after_lines}
        for line in after_lines:
            if _line_key(line) in known:
                continue
            by = chess.parse_square(line["by"]["square"])
            front = chess.parse_square(line["front"]["square"])
            if not _is_safe(after, by):
                continue
            # The piece in front must have to move: a king, or a piece S could win by taking it.
            # A queen attacking a defended queen only offers a trade, so it skewers nothing.
            front_type = after.piece_type_at(front)
            if front_type == chess.PAWN or (
                front_type != chess.KING and capture_gain(after, front, mover) <= 0
            ):
                continue
            motifs.append(_line_motif(step, line))

        origin = step.move.to_square
        moved = after.piece_type_at(origin)
        assert moved is not None
        for line in before_lines:
            if line["kind"] != "pin" or _line_key(line) not in standing:
                continue
            pinned = chess.parse_square(line["front"]["square"])
            pinned_type = after.piece_type_at(pinned)
            if (
                pinned_type in (None, chess.PAWN)
                or value(moved) >= value(pinned_type)
                or not after.attacks_mask(origin) & chess.BB_SQUARES[pinned]
                or not _wins_material(after, origin, pinned)
            ):
                continue
            motifs.append(
                Motif(
                    "pin",
                    step.ply,
                    step.san,
                    mover,
                    _line_squares(line),
                    f"{step.san} attacks the pinned {line['front']['piece']} on "
                    f"{line['front']['square']}, which can't get away",
                )
            )

    for defender, pinner, king in _pinned_defenders(step)[:1]:
        motifs.append(
            Motif(
                "pin",
                step.ply,
                step.san,
                mover,
                {
                    "by": chess.square_name(pinner),
                    "front": chess.square_name(defender),
                    "behind": chess.square_name(king),
                },
                f"{step.san}: {_describe(after, defender)} can't take on "
                f"{chess.square_name(step.move.to_square)}, because {_describe(after, pinner)} "
                f"pins it to the king",
            )
        )
    return motifs


def _pinned_defenders(step: Step) -> list[tuple[chess.Square, chess.Square, chess.Square]]:
    """Opponent pieces that would take on the moved piece's square if they weren't pinned.

    Only counts when the move then stands: it mates, or no legal capture on its square pays.
    Returns (defender, pinner, king) squares.
    """
    after, target, opponent = step.after, step.move.to_square, not step.mover
    king = after.king(opponent)
    if king is None or not (after.is_checkmate() or _is_safe(after, target)):
        return []
    found = []
    for defender in chess.SquareSet(after.attackers_mask(opponent, target)):
        ray = after.pin(opponent, defender)
        if defender == king or target in ray or len(ray) == 64:
            continue  # not pinned, or free to take along the pin line
        if see(after, _capture(after, defender, target)) < 0:
            continue  # it wouldn't take anyway
        found.append((defender, _pinner(after, king, defender), king))
    return found


def _pinner(board: chess.Board, king: chess.Square, pinned: chess.Square) -> chess.Square:
    """The piece pinning ``pinned`` to ``king``: the first piece beyond it, away from the king."""
    df = (chess.square_file(pinned) > chess.square_file(king)) - (
        chess.square_file(pinned) < chess.square_file(king)
    )
    dr = (chess.square_rank(pinned) > chess.square_rank(king)) - (
        chess.square_rank(pinned) < chess.square_rank(king)
    )
    file, rank_ = chess.square_file(pinned) + df, chess.square_rank(pinned) + dr
    while board.piece_at(chess.square(file, rank_)) is None:
        file, rank_ = file + df, rank_ + dr
    return chess.square(file, rank_)


def _capture(board: chess.Board, origin: chess.Square, target: chess.Square) -> chess.Move:
    promotes = board.piece_type_at(origin) == chess.PAWN and chess.square_rank(target) in (0, 7)
    return chess.Move(origin, target, promotion=chess.QUEEN if promotes else None)


def _line_squares(line: dict) -> dict[str, str | list[str]]:
    return {
        "by": line["by"]["square"],
        "front": line["front"]["square"],
        "behind": line["behind"]["square"],
    }


def _line_motif(step: Step, line: dict) -> Motif:
    front, behind = line["front"], line["behind"]
    verb, joiner = ("pins", "to") if line["kind"] == "pin" else ("skewers", "and")
    return Motif(
        line["kind"],
        step.ply,
        step.san,
        step.mover,
        _line_squares(line),
        f"{step.san}: the {line['by']['piece']} on {line['by']['square']} {verb} the "
        f"{front['piece']} on {front['square']} {joiner} the {behind['piece']} on "
        f"{behind['square']}",
    )


def _discovered(step: Step) -> list[Motif]:
    """A bishop, rook or queen whose line the move opened now attacks the king or a piece it can
    win. A discovered check is also a discovered attack when the moving piece wins material
    meanwhile, by capturing a piece or attacking one (as Lichess tags them)."""
    if step.before.is_castling(step.move):
        return []
    before, after, mover = step.before, step.after, step.mover
    enemies = after.occupied_co[not mover]
    moved_to = step.move.to_square
    line_pieces = (after.bishops | after.rooks | after.queens) & after.occupied_co[mover]
    motifs = []
    for origin in chess.SquareSet(line_pieces & ~chess.BB_SQUARES[moved_to]):
        revealed = after.attacks_mask(origin) & ~before.attacks_mask(origin) & enemies
        for target in chess.SquareSet(revealed):
            if not _is_target(after, origin, target):
                continue
            if after.piece_type_at(target) != chess.KING:
                what = f"an attack on {_describe(after, target)}"
                motifs.append(_discovery(step, "discoveredAttack", origin, target, what))
                continue
            motifs.append(_discovery(step, "discoveredCheck", origin, target, "check"))
            if len(after.checkers()) == 1:
                won = _won_by_moved_piece(step)
                if won is not None:
                    what = f"check, and {step.san} {won}"
                    motifs.append(_discovery(step, "discoveredAttack", origin, target, what))
    return motifs


def _won_by_moved_piece(step: Step) -> str | None:
    """What the moved piece takes or goes after, if it is a piece (not a pawn) worth winning."""
    before, after, to = step.before, step.after, step.move.to_square
    captured = before.piece_type_at(to)
    if captured not in (None, chess.PAWN, chess.KING):
        return f"takes {_describe(before, to)}"
    enemies = after.occupied_co[not step.mover] & ~after.kings
    for target in _sorted_targets(after, list(chess.SquareSet(after.attacks_mask(to) & enemies))):
        if _is_target(after, to, target):
            return f"attacks {_describe(after, target)}"
    return None


def _discovery(step: Step, theme: str, origin: chess.Square, target: chess.Square, what: str):
    return Motif(
        theme,
        step.ply,
        step.san,
        step.mover,
        {"by": chess.square_name(origin), "target": chess.square_name(target)},
        f"{step.san} uncovers {what} from {_describe(step.after, origin)}",
    )


def _double_check(step: Step) -> list[Motif]:
    checkers = list(step.after.checkers())
    if len(checkers) < 2:
        return []
    named = " and ".join(_describe(step.after, sq) for sq in checkers)
    return [
        Motif(
            "doubleCheck",
            step.ply,
            step.san,
            step.mover,
            {"checkers": [chess.square_name(sq) for sq in checkers]},
            f"{step.san} is double check, from {named}",
        )
    ]


def _hanging_piece(step: Step) -> list[Motif]:
    move, before = step.move, step.before
    captured = before.piece_type_at(move.to_square)
    if captured in (None, chess.PAWN, chess.KING) or move.promotion:
        return []
    if step.ply > 2:
        return []  # a free capture after the mover's own play is its payoff, not a hanging piece
    if step.previous is not None and step.previous.to_square == move.to_square:
        return []  # a recapture, not a piece left hanging
    if see(before, move) != value(captured):
        return []
    return [
        Motif(
            "hangingPiece",
            step.ply,
            step.san,
            step.mover,
            {"captured": chess.square_name(move.to_square)},
            f"{step.san} wins {_describe(before, move.to_square)} for nothing",
        )
    ]


def _sacrifice(step: Step) -> list[Motif]:
    sacrifice = find_sacrifice(step.before, (step.move, *step.following))
    if sacrifice is None or not sacrifice.accepted:
        return []
    square = sacrifice.squares[0]
    taker = step.after.san(step.following[0])
    summary = (
        f"{step.san} gives up {_describe(step.after, square)} ({sacrifice.points} points net); "
        f"{taker} takes it"
    )
    return [
        Motif(
            "sacrifice",
            step.ply,
            step.san,
            step.mover,
            {"offered": [chess.square_name(sq) for sq in sacrifice.squares]},
            summary,
        )
    ]


MOVE_DETECTORS: tuple[Callable[[Step], list[Motif]], ...] = (
    _fork,
    _pins_and_skewers,
    _discovered,
    _double_check,
    _hanging_piece,
    _sacrifice,
)


# Mates


def _mates(start: chess.Board, moves: Sequence[chess.Move], final: chess.Board) -> list[Motif]:
    winner = not final.turn
    mover = start.turn
    winner_moves = sum(
        1 for i in range(len(moves)) if (mover if i % 2 == 0 else not mover) == winner
    )
    last = start.copy(stack=False)
    for move in moves[:-1]:
        last.push(move)
    san = last.san(moves[-1])
    ply = len(moves)
    king = final.king(final.turn)
    assert king is not None
    checkers = list(final.checkers())
    squares = {
        "king": chess.square_name(king),
        "checkers": [chess.square_name(s) for s in checkers],
    }

    found = [Motif("mate", ply, san, winner, squares, f"{san} is checkmate")]
    if winner_moves:
        found.append(
            Motif(
                f"mateIn{min(winner_moves, MAX_MATE_IN)}",
                ply,
                san,
                winner,
                squares,
                f"checkmate in {winner_moves} move{'s' if winner_moves > 1 else ''}, ending {san}",
            )
        )
    if _is_back_rank_mate(final, king, checkers):
        found.append(
            Motif("backRankMate", ply, san, winner, squares, f"{san} mates on the back rank")
        )
    if _is_smothered_mate(final, king, checkers):
        found.append(
            Motif("smotheredMate", ply, san, winner, squares, f"{san} is a smothered mate")
        )
    return found


def _is_back_rank_mate(
    board: chess.Board, king: chess.Square, checkers: list[chess.Square]
) -> bool:
    color = board.turn
    back_rank = 0 if color == chess.WHITE else 7
    if chess.square_rank(king) != back_rank or len(checkers) != 1:
        return False
    checker = checkers[0]
    if board.piece_type_at(checker) not in (chess.ROOK, chess.QUEEN):
        return False
    if chess.square_rank(checker) != back_rank:
        return False
    forward = 1 if color == chess.WHITE else -1
    file = chess.square_file(king)
    in_front = [
        chess.square(f, back_rank + forward) for f in (file - 1, file, file + 1) if 0 <= f < 8
    ]
    return all(board.color_at(sq) == color for sq in in_front)


def _is_smothered_mate(
    board: chess.Board, king: chess.Square, checkers: list[chess.Square]
) -> bool:
    if len(checkers) != 1 or board.piece_type_at(checkers[0]) != chess.KNIGHT:
        return False
    color = board.turn
    return all(board.color_at(sq) == color for sq in chess.SquareSet(chess.BB_KING_ATTACKS[king]))
