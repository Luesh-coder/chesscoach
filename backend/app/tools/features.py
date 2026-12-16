"""Static facts about a position, from python-chess alone (no engine), and the
``position_features`` tool.

The pure functions here are shared: the motif detectors build on them, and the analysis worker
will use them to tag mistakes with skills. Definitions:

* **Exchange value (SEE).** ``see(board, move)`` is the material the side making a capture ends up
  with if both sides keep capturing on that square in the best order (cheapest piece first) and
  stop when it no longer pays. Pieces lined up behind each other join in. Pins are ignored after
  the first capture, as in engines' SEE.
* **Hanging.** A piece is hanging if the opponent has a legal capture on its square that wins
  material by exchange. A pawn-defended knight attacked by a queen is not hanging; the same
  knight attacked by a pawn is.
* **Pins and skewers.** A bishop, rook or queen with two enemy pieces on its line: a pin if the
  piece behind is the king or worth more than the one in front, a skewer if the front piece is
  the king or worth more than the (non-pawn) piece behind. Either counts only if taking the
  piece behind would pay: it is the king, worth more than the attacker, or undefended.
* **Sacrifice.** A move that offers at least 2 points net (a minor piece for a pawn, or the
  exchange) by exchange value, or after which the opponent's reply leaves the mover 2 points
  behind for good. See ``find_sacrifice``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

import chess

from app.tools.context import TurnContext
from app.tools.registry import registry
from app.tools.schemas import (
    FEN,
    MoveText,
    PositionRef,
    SideToMove,
    ToolInput,
    ToolOutput,
    parse_move,
)

PIECE_VALUES = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 0,  # never captured; see rank() for ordering targets
}
KING_RANK = 100  # the king outranks everything when comparing targets
MAX_LISTED = 10

PieceName = Literal["pawn", "knight", "bishop", "rook", "queen", "king"]

_ROOK_DIRECTIONS = ((0, 1), (0, -1), (1, 0), (-1, 0))
_BISHOP_DIRECTIONS = ((1, 1), (1, -1), (-1, 1), (-1, -1))
_DIRECTIONS = {
    chess.BISHOP: _BISHOP_DIRECTIONS,
    chess.ROOK: _ROOK_DIRECTIONS,
    chess.QUEEN: _ROOK_DIRECTIONS + _BISHOP_DIRECTIONS,
}


def value(piece_type: chess.PieceType) -> int:
    return PIECE_VALUES[piece_type]


def rank(piece_type: chess.PieceType) -> int:
    """Value for comparing targets, with the king above everything."""
    return KING_RANK if piece_type == chess.KING else PIECE_VALUES[piece_type]


def piece_name(piece_type: chess.PieceType) -> PieceName:
    return chess.piece_name(piece_type)  # type: ignore[return-value]


def color_name(color: chess.Color) -> SideToMove:
    return "white" if color == chess.WHITE else "black"


# Exchanges


def _cheapest_attacker(
    board: chess.Board, color: chess.Color, square: chess.Square, occupied: int
) -> chess.Square | None:
    attackers = board.attackers_mask(color, square, occupied) & occupied
    if not attackers:
        return None
    for piece_type in chess.PIECE_TYPES:  # pawn first, king last
        candidates = attackers & board.pieces_mask(piece_type, color)
        if candidates:
            return chess.lsb(candidates)
    return None


def see(board: chess.Board, move: chess.Move) -> int:
    """Net material for the side to move from capture ``move`` and the exchange after it.

    A move that captures nothing scores 0 for the capture itself, so ``see`` of a quiet move is
    minus whatever the opponent can win on the destination square.
    """
    to_square = move.to_square
    occupied = board.occupied & ~chess.BB_SQUARES[move.from_square]
    if board.is_en_passant(move):
        captured = 1
        occupied &= ~chess.BB_SQUARES[to_square + (-8 if board.turn == chess.WHITE else 8)]
    else:
        target = board.piece_type_at(to_square)
        captured = value(target) if target else 0
    mover = board.piece_type_at(move.from_square)
    assert mover is not None, "see() needs a move from an occupied square"
    on_square = value(move.promotion or mover)
    if move.promotion:
        captured += value(move.promotion) - 1

    gains = [captured]
    side = not board.turn
    while (attacker := _cheapest_attacker(board, side, to_square, occupied)) is not None:
        attacker_type = board.piece_type_at(attacker)
        assert attacker_type is not None
        if attacker_type == chess.KING and (
            _cheapest_attacker(board, not side, to_square, occupied & ~chess.BB_SQUARES[attacker])
            is not None
        ):
            break  # the king can't recapture onto a defended square
        gains.append(on_square - gains[-1])
        on_square = value(attacker_type)
        occupied &= ~chess.BB_SQUARES[attacker]
        side = not side
    # Each side may stop capturing when continuing would cost it.
    for i in range(len(gains) - 1, 0, -1):
        gains[i - 1] = -max(-gains[i - 1], gains[i])
    return gains[0]


def as_side(board: chess.Board, color: chess.Color) -> chess.Board:
    """``board`` with ``color`` to move, for asking what that side could capture."""
    if board.turn == color:
        return board
    flipped = board.copy(stack=False)
    flipped.turn = color
    flipped.ep_square = None
    return flipped


def _captures_by_square(board: chess.Board) -> dict[chess.Square, list[chess.Move]]:
    captures: dict[chess.Square, list[chess.Move]] = defaultdict(list)
    for move in board.generate_legal_captures():
        captures[move.to_square].append(move)
    return captures


def capture_gain(board: chess.Board, square: chess.Square, by: chess.Color) -> int:
    """Best material ``by`` can win with a legal capture on ``square``; 0 if none pays."""
    side_board = as_side(board, by)
    gains = [see(side_board, m) for m in _captures_by_square(side_board).get(square, [])]
    return max([0, *gains])


# Facts


def material(board: chess.Board) -> dict:
    sides = {}
    for color in chess.COLORS:
        counts = {
            chess.piece_name(t) + "s": len(board.pieces(t, color))
            for t in chess.PIECE_TYPES
            if t != chess.KING
        }
        sides[color_name(color)] = {**counts, "points": points(board, color)}
    return {**sides, "balance": sides["white"]["points"] - sides["black"]["points"]}


def hanging_pieces(board: chess.Board, color: chess.Color) -> list[dict]:
    """``color``'s pieces (not the king) the opponent could win by a capture now."""
    opponent = not color
    side_board = as_side(board, opponent)
    captures = _captures_by_square(side_board)
    hanging = []
    for square in chess.SquareSet(board.occupied_co[color] & ~board.kings):
        moves = captures.get(square)
        if not moves:
            continue
        loss = max(see(side_board, m) for m in moves)
        if loss > 0:
            piece_type = board.piece_type_at(square)
            assert piece_type is not None
            hanging.append(
                {
                    "color": color_name(color),
                    "square": chess.square_name(square),
                    "piece": piece_name(piece_type),
                    "attacked_by": _square_names(board.attackers(opponent, square)),
                    "defended_by": _square_names(board.attackers(color, square)),
                    "loss": loss,
                }
            )
    return hanging


def undefended_pieces(board: chess.Board, color: chess.Color) -> list[dict]:
    """``color``'s knights, bishops, rooks and queens that nothing defends."""
    pieces = board.occupied_co[color] & ~board.pawns & ~board.kings
    return [
        {
            "color": color_name(color),
            "square": chess.square_name(square),
            "piece": piece_name(board.piece_type_at(square)),  # type: ignore[arg-type]
        }
        for square in chess.SquareSet(pieces)
        if not board.attackers_mask(color, square)
    ]


def line_attacks(board: chess.Board, color: chess.Color) -> list[dict]:
    """Pins and skewers by ``color``'s bishops, rooks and queens."""
    found = []
    for piece_type, directions in _DIRECTIONS.items():
        for origin in board.pieces(piece_type, color):
            for df, dr in directions:
                pieces = _next_pieces(board, origin, df, dr, limit=2)
                if len(pieces) < 2:
                    continue
                first, second = pieces
                front, behind = board.piece_at(first), board.piece_at(second)
                assert front is not None and behind is not None
                if front.color == color or behind.color == color:
                    continue
                kind = _line_kind(front.piece_type, behind.piece_type)
                if kind is None:
                    continue
                # It only bites if taking the piece behind would pay: the king, something worth
                # more than the attacker, or something undefended once the front piece is out of
                # the way (a king in front of a skewer can't keep guarding the piece behind it).
                without_front = board.occupied & ~chess.BB_SQUARES[first]
                defenders = board.attackers_mask(behind.color, second, without_front)
                if not (
                    behind.piece_type == chess.KING
                    or value(behind.piece_type) > value(piece_type)
                    or not defenders & ~chess.BB_SQUARES[first]
                ):
                    continue
                found.append(
                    {
                        "kind": kind,
                        "side": color_name(color),
                        "by": _placed(board, origin),
                        "front": _placed(board, first),
                        "behind": _placed(board, second),
                        "absolute": behind.piece_type == chess.KING,
                    }
                )
    return found


def _line_kind(front: chess.PieceType, behind: chess.PieceType) -> str | None:
    if front == chess.KING:
        return "skewer" if behind != chess.PAWN else None
    if behind == chess.KING or value(behind) > value(front):
        return "pin"
    if value(front) > value(behind) and behind != chess.PAWN:
        return "skewer"
    return None


def _next_pieces(
    board: chess.Board, origin: chess.Square, df: int, dr: int, *, limit: int
) -> list[chess.Square]:
    """The first ``limit`` occupied squares walking from ``origin`` in direction (df, dr)."""
    found: list[chess.Square] = []
    file, rank_ = chess.square_file(origin), chess.square_rank(origin)
    while len(found) < limit:
        file, rank_ = file + df, rank_ + dr
        if not (0 <= file < 8 and 0 <= rank_ < 8):
            break
        square = chess.square(file, rank_)
        if board.piece_at(square) is not None:
            found.append(square)
    return found


def checking_moves(board: chess.Board) -> list[str]:
    checks = [board.san(m) for m in board.legal_moves if board.gives_check(m)]
    return checks[:MAX_LISTED]


def winning_captures(board: chess.Board) -> list[dict]:
    """The side to move's captures that win material by exchange, best first."""
    wins = [
        {"move": board.san(m), "gain": gain}
        for m in board.generate_legal_captures()
        if (gain := see(board, m)) > 0
    ]
    wins.sort(key=lambda w: -w["gain"])
    return wins[:MAX_LISTED]


def extract(board: chess.Board) -> dict:
    return {
        "position": PositionRef.from_board(board),
        "in_check": board.is_check(),
        "material": material(board),
        "hanging": [*hanging_pieces(board, chess.WHITE), *hanging_pieces(board, chess.BLACK)],
        "undefended": [
            *undefended_pieces(board, chess.WHITE),
            *undefended_pieces(board, chess.BLACK),
        ],
        "pins_and_skewers": [
            *line_attacks(board, chess.WHITE),
            *line_attacks(board, chess.BLACK),
        ],
        "checks": checking_moves(board),
        "winning_captures": winning_captures(board),
    }


def move_facts(board: chess.Board, move: chess.Move) -> dict:
    piece_type = board.piece_type_at(move.from_square)
    assert piece_type is not None
    if board.is_en_passant(move):
        captured: chess.PieceType | None = chess.PAWN
    else:
        captured = board.piece_type_at(move.to_square)
    return {
        "san": board.san(move),
        "uci": move.uci(),
        "piece": piece_name(piece_type),
        "from_square": chess.square_name(move.from_square),
        "to_square": chess.square_name(move.to_square),
        "captured": piece_name(captured) if captured else None,
        "promotion": piece_name(move.promotion) if move.promotion else None,
        "gives_check": board.gives_check(move),
        "is_castling": board.is_castling(move),
        "exchange": see(board, move) if captured else None,
    }


def compare(board: chess.Board, move: chess.Move, after: chess.Board) -> dict:
    """What ``move`` changed for the side that made it."""
    mover = board.turn
    facts = move_facts(board, move)
    captured = chess.PIECE_NAMES.index(facts["captured"]) if facts["captured"] else None
    gained = value(captured) if captured else 0
    if move.promotion:
        gained += value(move.promotion) - value(chess.PAWN)

    enemies = after.occupied_co[not mover] & ~after.pawns & ~after.kings

    def attacked(b: chess.Board) -> set[chess.Square]:
        return {sq for sq in chess.SquareSet(enemies) if b.attackers_mask(mover, sq)}

    # Everything the moved piece hits, plus anything newly attacked by others (discoveries).
    by_moved_piece = set(chess.SquareSet(after.attacks_mask(move.to_square) & enemies))
    newly_attacked = attacked(after) - attacked(board)
    new_attacks = [_placed(after, sq) for sq in sorted(by_moved_piece | newly_attacked)]
    before_hanging = {(h["square"], h["piece"]) for h in hanging_pieces(board, mover)}
    left_hanging = [
        h for h in hanging_pieces(after, mover) if (h["square"], h["piece"]) not in before_hanging
    ]
    before_lines = {_line_key(x) for x in line_attacks(board, mover)}
    new_lines = [x for x in line_attacks(after, mover) if _line_key(x) not in before_lines]
    return {
        "move": facts,
        "changes": {
            "material_gained": gained,
            "new_attacks": new_attacks,
            "left_hanging": left_hanging,
            "new_pins_and_skewers": new_lines,
        },
    }


def _line_key(line: dict) -> tuple:
    return (line["kind"], line["by"]["square"], line["front"]["square"], line["behind"]["square"])


# Sacrifices


def points(board: chess.Board, color: chess.Color) -> int:
    """``color``'s material in points (P1 N3 B3 R5 Q9)."""
    return sum(value(t) * len(board.pieces(t, color)) for t in chess.PIECE_TYPES)


def side_balance(board: chess.Board, color: chess.Color) -> int:
    """Material balance from ``color``'s side: its points minus the opponent's."""
    return points(board, color) - points(board, not color)


@dataclass(frozen=True)
class Offer:
    """Material a move puts up for capture."""

    points: int  # net: what the opponent can win right after the move, minus what it already could
    squares: tuple[chess.Square, ...]  # where the opponent can take it


def offered_material(board: chess.Board, move: chess.Move) -> Offer:
    """What ``move`` offers the opponent, judged by exchange value.

    For each of the mover's pieces, the material the opponent could win by a legal capture right
    after the move, minus what it could already win from that piece before, minus what the move
    itself captured or gained by promoting. So ``Bxh7+ Kxh7`` offers 2 points (a bishop for a
    pawn), a defended rook taking a knight offers 2, and a capture that exposes a piece worth no
    more than what it took offers nothing. Pieces the opponent can't legally take now, e.g.
    because it must answer a check, offer nothing.
    """
    mover = board.turn
    after = board.copy(stack=False)
    after.push(move)
    before_loss = {chess.parse_square(h["square"]): h["loss"] for h in hanging_pieces(board, mover)}
    gained = 0
    if board.is_en_passant(move):
        gained = value(chess.PAWN)
    elif (captured := board.piece_type_at(move.to_square)) is not None:
        gained = value(captured)
    if move.promotion:
        gained += value(move.promotion) - value(chess.PAWN)

    best, squares = 0, []
    for h in hanging_pieces(after, mover):
        square = chess.parse_square(h["square"])
        origin = move.from_square if square == move.to_square else square
        net = h["loss"] - before_loss.get(origin, 0) - gained
        if net > best:
            best, squares = net, [square]
        elif net == best and net > 0:
            squares.append(square)
    return Offer(points=best, squares=tuple(squares))


@dataclass(frozen=True)
class Dip:
    """Material the opponent's reply wins and the mover's next move doesn't win back."""

    points: int
    square: chess.Square  # where the reply captured


def material_dip(board: chess.Board, moves: Sequence[chess.Move]) -> Dip | None:
    """How far the mover of ``moves[0]`` ends up behind after the opponent's reply ``moves[1]``.

    Measured from the mover's balance before ``moves[0]``, net of what the mover wins straight
    back with its next move in the line (``moves[2]``: a capture or a promotion); when the line
    stops at the reply, net of what retaking on the reply's square would win. Either is valued by
    exchange, starting with the opponent's legal recaptures, so a pinned piece can't recapture.
    ``Rxe7 Rxe7 Qxe7`` (a bishop and a rook for a rook) is no sacrifice, but
    ``Qxg8+ Rxg8 Rxg8+``, where the king then takes the rook, still gives up the queen for a
    rook. Returns None when the reply wins nothing that sticks.
    """
    if len(moves) < 2:
        return None
    mover = board.turn
    start = side_balance(board, mover)
    line = board.copy(stack=False)
    line.push(moves[0])
    reply = moves[1]
    if not line.is_capture(reply):
        return None
    line.push(reply)
    after_reply = side_balance(line, mover)
    back = 0
    if len(moves) == 2:
        back = capture_gain(line, reply.to_square, mover)
    else:
        nxt = line.copy(stack=False)
        nxt.push(moves[2])
        kept = side_balance(nxt, mover) - capture_gain(nxt, moves[2].to_square, not mover)
        back = max(0, kept - after_reply)
    deficit = start - (after_reply + back)
    return Dip(points=deficit, square=reply.to_square) if deficit > 0 else None


SACRIFICE_MIN_POINTS = 2  # a minor piece for a pawn, or the exchange; pawn gambits don't count


@dataclass(frozen=True)
class Sacrifice:
    points: int  # material given up, net
    squares: tuple[chess.Square, ...]  # the material offered, or where the reply took it
    accepted: bool  # the reply in the line took it


def find_sacrifice(board: chess.Board, moves: Sequence[chess.Move]) -> Sacrifice | None:
    """Is ``moves[0]`` a sacrifice? ``moves[1:]`` is how the line goes on, if known.

    A sacrifice offers at least ``SACRIFICE_MIN_POINTS`` (see ``offered_material``), or leaves the
    mover that far behind after the opponent's reply (see ``material_dip``). When the reply takes
    what was offered, the line decides: if the mover wins it straight back, it was a trade. A
    move out of check offers nothing (what it leaves en prise is forced, not chosen), but it can
    still give material up, as when a queen takes the checking piece and is taken.
    """
    if not moves:
        return None
    offer = Offer(0, ()) if board.is_check() else offered_material(board, moves[0])
    dip = material_dip(board, moves)
    reply = moves[1] if len(moves) > 1 else None
    taken = reply is not None and reply.to_square in offer.squares
    if (
        dip is not None
        and dip.points >= SACRIFICE_MIN_POINTS
        and (taken or dip.points >= offer.points)
    ):
        return Sacrifice(points=dip.points, squares=(dip.square,), accepted=True)
    if taken or offer.points < SACRIFICE_MIN_POINTS:
        return None
    return Sacrifice(points=offer.points, squares=offer.squares, accepted=False)


# King safety


def king_zone(board: chess.Board, color: chess.Color) -> dict:
    """How exposed ``color``'s king is: its pawn shield, the squares around it the enemy attacks,
    the enemy pieces doing so, and the files beside it with none of its own pawns."""
    king = board.king(color)
    assert king is not None
    enemy = not color
    zone = chess.BB_KING_ATTACKS[king] | chess.BB_SQUARES[king]
    attacked = [sq for sq in chess.SquareSet(zone) if board.attackers_mask(enemy, sq)]
    attackers: set[chess.Square] = set()
    for sq in attacked:
        attackers |= set(board.attackers(enemy, sq))

    file, rank_ = chess.square_file(king), chess.square_rank(king)
    forward = 1 if color == chess.WHITE else -1
    files = [f for f in (file - 1, file, file + 1) if 0 <= f < 8]
    own_pawns = board.pieces_mask(chess.PAWN, color)
    shield = [
        chess.square(f, rank_ + forward * step)
        for f in files
        for step in (1, 2)
        if 0 <= rank_ + forward * step < 8
        and own_pawns & chess.BB_SQUARES[chess.square(f, rank_ + forward * step)]
    ]
    open_files = [chess.FILE_NAMES[f] for f in files if not own_pawns & chess.BB_FILES[f]]
    return {
        "color": color_name(color),
        "square": chess.square_name(king),
        "in_check": board.is_check() and board.turn == color,
        "shield_pawns": _square_names(sorted(shield)),
        "attacked_squares": _square_names(sorted(attacked)),
        "attackers": [_placed(board, sq) for sq in sorted(attackers)],
        "open_files": open_files,
    }


def _placed(board: chess.Board, square: chess.Square) -> dict:
    piece_type = board.piece_type_at(square)
    assert piece_type is not None
    return {"square": chess.square_name(square), "piece": piece_name(piece_type)}


def _square_names(squares: Iterable[chess.Square]) -> list[str]:
    return [chess.square_name(sq) for sq in squares]


# The tool


class Placed(ToolOutput):
    square: str
    piece: PieceName


class SideMaterial(ToolOutput):
    pawns: int
    knights: int
    bishops: int
    rooks: int
    queens: int
    points: int


class Material(ToolOutput):
    white: SideMaterial
    black: SideMaterial
    balance: int  # White's points minus Black's (P1 N3 B3 R5 Q9)


class PieceFact(ToolOutput):
    color: SideToMove
    square: str
    piece: PieceName


class HangingPiece(PieceFact):
    attacked_by: list[str]
    defended_by: list[str]
    loss: int  # material the opponent wins by capturing it, after the exchange


class LineAttack(ToolOutput):
    kind: Literal["pin", "skewer"]
    side: SideToMove  # the side doing the pinning or skewering
    by: Placed
    front: Placed
    behind: Placed
    absolute: bool  # the piece behind is the king, so the front piece can't legally move off


class Capture(ToolOutput):
    move: str
    gain: int


class KingZone(ToolOutput):
    color: SideToMove
    square: str
    in_check: bool
    shield_pawns: list[str]  # own pawns one or two squares in front, on the king's and next files
    attacked_squares: list[str]  # the king's square and those around it that the enemy attacks
    attackers: list[Placed]  # enemy pieces attacking those squares
    open_files: list[str]  # the king's file and the files beside it with none of its own pawns


class Features(ToolOutput):
    position: PositionRef
    in_check: bool
    material: Material
    hanging: list[HangingPiece]
    undefended: list[PieceFact]
    pins_and_skewers: list[LineAttack]
    checks: list[str]
    winning_captures: list[Capture]


class MoveFacts(ToolOutput):
    san: str
    uci: str
    piece: PieceName
    from_square: str
    to_square: str
    captured: PieceName | None
    promotion: PieceName | None
    gives_check: bool
    is_castling: bool
    exchange: int | None  # for captures: material won (negative: lost) after the exchange


class MoveChanges(ToolOutput):
    material_gained: int  # captured now, plus promotion
    new_attacks: list[Placed]  # enemy pieces (not pawns or the king) now attacked by the mover
    left_hanging: list[HangingPiece]  # the mover's pieces newly winnable by the opponent
    new_pins_and_skewers: list[LineAttack]


class FeaturesInput(ToolInput):
    fen: FEN
    move: MoveText | None = None


class FeaturesOutput(ToolOutput):
    features: Features
    move: MoveFacts | None = None
    after: Features | None = None
    changes: MoveChanges | None = None


@registry.tool(timeout_s=2)
async def position_features(args: FeaturesInput, ctx: TurnContext) -> FeaturesOutput:
    """Static facts about a position, computed by rules, not an engine: material (balance from
    White's side, P1 N3 B3 R5 Q9), hanging pieces (pieces the opponent can win by a capture,
    with the exchange counted), undefended pieces, pins and skewers, the side to move's checks
    and winning captures. With 'move' (SAN or UCI), also the move's facts, the same features
    after it, and what it changed: material gained, enemy pieces newly attacked, the mover's
    pieces it left hanging, new pins and skewers. Use it to explain why a move is good or bad;
    use analyze_position to find which move is best."""
    board = chess.Board(args.fen)
    output: dict = {"features": extract(board)}
    if args.move is not None:
        move = parse_move(board, args.move)
        after = board.copy(stack=False)
        after.push(move)
        output.update(compare(board, move, after))
        output["after"] = extract(after)
    return FeaturesOutput.model_validate(output)
