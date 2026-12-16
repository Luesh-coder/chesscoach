import chess
import pytest

from app.tools import features as f
from app.tools.context import TurnContext
from app.tools.registry import ToolRegistry, registry

START = chess.STARTING_FEN
AFTER_E4_D5 = "rnbqkbnr/ppp1pppp/8/3p4/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"
RUY_D6 = "r1bqkbnr/ppp2ppp/2np4/1B2p3/4P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 0 4"


def board(fen: str) -> chess.Board:
    return chess.Board(fen)


def squares(facts: list[dict]) -> list[str]:
    return [fact["square"] for fact in facts]


# Material


def test_material_counts_and_balance():
    m = f.material(board("4k3/8/8/8/8/8/PPN5/4K3 w - - 0 1"))
    assert m["white"] == {
        "pawns": 2, "knights": 1, "bishops": 0, "rooks": 0, "queens": 0, "points": 5,
    }  # fmt: skip
    assert m["black"]["points"] == 0
    assert m["balance"] == 5
    assert f.material(board(START))["balance"] == 0


# Exchanges


@pytest.mark.parametrize(
    ("fen", "san", "expected"),
    [
        ("4k3/8/8/3p4/8/8/8/3QK3 w - - 0 1", "Qxd5", 1),  # free pawn
        ("4k3/2p5/3p4/8/8/8/8/3QK3 w - - 0 1", "Qxd6", -8),  # queen for a defended pawn
        ("4k3/8/2p5/3p4/8/4N3/8/4K3 w - - 0 1", "Nxd5", -2),  # knight for a pawn
        ("3r2k1/8/8/3p4/8/8/3R4/3R2K1 w - - 0 1", "Rxd5", 1),  # the second rook joins in
        ("4k3/8/2p5/3n4/4P3/8/8/4K3 w - - 0 1", "exd5", 2),  # pawn takes knight, pawn retakes
        (AFTER_E4_D5, "exd5", 0),  # pawn for pawn
        ("4k3/8/8/8/8/8/8/4K3 w - - 0 1", "Kd1", 0),  # not a capture
    ],
)
def test_see(fen, san, expected):
    b = board(fen)
    assert f.see(b, b.parse_san(san)) == expected


def test_see_en_passant_and_promotion():
    ep = board("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 2")
    assert f.see(ep, ep.parse_san("exd6")) == 1
    promo = board("1r2k3/P7/8/8/8/8/8/4K3 w - - 0 1")
    assert f.see(promo, promo.parse_san("axb8=Q+")) == 5 + 8


def test_king_cannot_recapture_onto_a_defended_square():
    # Rxe2 wins the pawn: the king can't take back because the bishop guards e2.
    b = board("4r1k1/8/8/8/8/8/4PK2/3b4 b - - 0 1")
    assert f.see(b, b.parse_san("Rxe2+")) == 1


# Hanging and undefended pieces


def test_defended_knight_attacked_by_a_queen_is_not_hanging():
    assert f.hanging_pieces(board("4k3/8/2p5/3n4/8/8/3Q4/4K3 w - - 0 1"), chess.BLACK) == []


def test_knight_attacked_by_a_pawn_is_hanging():
    [hanging] = f.hanging_pieces(board("4k3/8/2p5/3n4/4P3/8/8/4K3 w - - 0 1"), chess.BLACK)
    assert hanging == {
        "color": "black",
        "square": "d5",
        "piece": "knight",
        "attacked_by": ["e4"],
        "defended_by": ["c6"],
        "loss": 2,
    }


def test_attack_by_a_pinned_piece_does_not_count():
    # The knight on e2 attacks d4 but is pinned to its king by the rook on e8.
    b = board("4r1k1/8/8/8/3b4/8/4N3/4K3 w - - 0 1")
    assert "d4" not in squares(f.hanging_pieces(b, chess.BLACK))
    assert "d4" in squares(f.undefended_pieces(b, chess.BLACK))


def test_threats_against_the_side_to_move_are_listed():
    # Black to move; White's bishop attacks the undefended rook on a8.
    b = board("r3k3/8/8/8/8/8/6B1/4K3 b - - 0 1")
    assert squares(f.hanging_pieces(b, chess.BLACK)) == ["a8"]


def test_kings_and_pawns_are_never_undefended_pieces():
    assert f.undefended_pieces(board("4k3/8/8/8/8/8/P7/4K3 w - - 0 1"), chess.WHITE) == []


# Pins and skewers


def test_absolute_pin():
    [pin] = f.line_attacks(board(RUY_D6), chess.WHITE)
    assert pin == {
        "kind": "pin",
        "side": "white",
        "by": {"square": "b5", "piece": "bishop"},
        "front": {"square": "c6", "piece": "knight"},
        "behind": {"square": "e8", "piece": "king"},
        "absolute": True,
    }


def test_relative_pin_to_the_queen():
    [pin] = f.line_attacks(board("4q1k1/8/8/4n3/8/8/8/4R1K1 w - - 0 1"), chess.WHITE)
    assert (pin["kind"], pin["front"]["piece"], pin["behind"]["piece"]) == (
        "pin",
        "knight",
        "queen",
    )
    assert pin["absolute"] is False


def test_skewer_through_the_king():
    [skewer] = f.line_attacks(board("q7/8/8/8/k7/8/8/R3K3 b - - 0 1"), chess.WHITE)
    assert skewer["kind"] == "skewer"
    assert (skewer["front"]["piece"], skewer["behind"]["piece"]) == ("king", "queen")


def test_pin_that_would_not_pay_is_ignored():
    # After 2.Qg4 the queen "pins" g7 to the knight on g8, but the knight is defended by the
    # rook on h8 and is worth less than the queen.
    b = board(AFTER_E4_D5)
    b.push_san("Qg4")
    assert f.line_attacks(b, chess.WHITE) == []


# Moves


def test_queen_blunder_is_left_hanging():
    b = board(AFTER_E4_D5)
    move = b.parse_san("Qg4")
    after = b.copy()
    after.push(move)
    result = f.compare(b, move, after)

    assert result["move"]["piece"] == "queen"
    assert result["move"]["captured"] is None
    changes = result["changes"]
    assert changes["material_gained"] == 0
    [hanging] = changes["left_hanging"]
    assert (hanging["square"], hanging["piece"], hanging["loss"]) == ("g4", "queen", 9)
    assert hanging["attacked_by"] == ["c8"]


def test_knight_fork_attacks_king_and_rook():
    b = board("r3k3/8/8/1N6/8/8/8/4K3 w - - 0 1")
    move = b.parse_san("Nc7+")
    after = b.copy()
    after.push(move)
    result = f.compare(b, move, after)
    assert result["move"]["gives_check"] is True
    assert {"square": "a8", "piece": "rook"} in result["changes"]["new_attacks"]


def test_material_gained_by_promotion_and_en_passant():
    promo = board("4k3/P7/8/8/8/8/8/4K3 w - - 0 1")
    move = promo.parse_san("a8=Q+")
    after = promo.copy()
    after.push(move)
    assert f.compare(promo, move, after)["changes"]["material_gained"] == 8

    ep = board("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 2")
    move = ep.parse_san("exd6")
    after = ep.copy()
    after.push(move)
    result = f.compare(ep, move, after)
    assert result["move"]["captured"] == "pawn"
    assert result["changes"]["material_gained"] == 1


def test_checks_and_winning_captures_for_the_side_to_move():
    b = board("r3k3/8/8/8/8/8/6B1/4K2R w K - 0 1")
    facts = f.extract(b)
    assert "Bxa8" in [c["move"] for c in facts["winning_captures"]]
    assert {"Bc6+", "Rh8+"} <= set(facts["checks"])


# Sacrifices

GREEK_GIFT = "r1bq1rk1/pppn1ppp/4p3/3pP3/1b1P4/2NB1N2/PPP2PPP/R1BQK2R w KQ - 0 8"


def line(fen: str, *sans: str) -> tuple[chess.Board, list[chess.Move]]:
    start = board(fen)
    current, moves = start.copy(), []
    for san in sans:
        moves.append(current.parse_san(san))
        current.push(moves[-1])
    return start, moves


def test_side_balance():
    b = board("4k3/8/8/8/8/8/PPN5/4K3 w - - 0 1")
    assert f.side_balance(b, chess.WHITE) == 5
    assert f.side_balance(b, chess.BLACK) == -5


@pytest.mark.parametrize(
    ("fen", "sans", "points", "square"),
    [
        (GREEK_GIFT, ["Bxh7+", "Kxh7", "Ng5+"], 2, "h7"),  # a bishop for a pawn
        ("4k3/8/1p6/2n5/8/8/8/2R1K3 w - - 0 1", ["Rxc5", "bxc5"], 2, "c5"),  # the exchange
    ],
)
def test_accepted_sacrifice(fen, sans, points, square):
    b, moves = line(fen, *sans)
    assert f.offered_material(b, moves[0]).points == points
    sacrifice = f.find_sacrifice(b, moves)
    assert sacrifice == f.Sacrifice(
        points=points, squares=(chess.parse_square(square),), accepted=True
    )
    # Without the reply, the offer alone still makes it a sacrifice, just not an accepted one.
    assert f.find_sacrifice(b, moves[:1]) == f.Sacrifice(
        points=points, squares=(chess.parse_square(square),), accepted=False
    )


@pytest.mark.parametrize(
    ("fen", "sans"),
    [
        # A bishop and a rook for a rook: the mover is ahead once the exchange ends.
        ("4r1k1/4b3/8/8/8/8/4R3/4Q1K1 w - - 0 1", ["Rxe7", "Rxe7", "Qxe7"]),
        (AFTER_E4_D5, ["exd5", "Qxd5"]),  # pawn for pawn
        # The King's Gambit offers a pawn: too little to count.
        ("rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2", ["f4", "exf4"]),
    ],
)
def test_not_a_sacrifice(fen, sans):
    b, moves = line(fen, *sans)
    assert f.find_sacrifice(b, moves) is None


def test_a_piece_already_hanging_is_not_offered_by_the_move():
    b, moves = line("4k3/8/8/8/8/8/1b6/R3K3 w - - 0 1", "Kf2", "Bxa1")
    assert f.offered_material(b, moves[0]).points == 0
    assert f.find_sacrifice(b, moves[:1]) is None
    # Letting the opponent take it is still giving it up.
    assert f.find_sacrifice(b, moves) == f.Sacrifice(points=5, squares=(chess.A1,), accepted=True)


def test_a_piece_the_opponent_cannot_take_while_in_check_is_not_offered():
    # The rook on d1 guards the knight on d4 against the rook on d8. Moving it away leaves the
    # knight en prise, unless the move is a check that Black must answer first.
    fen = "3r3k/8/8/8/3N4/8/8/1K1R4 w - - 0 1"
    b, quiet = line(fen, "Rf1")
    assert f.offered_material(b, quiet[0]) == f.Offer(points=3, squares=(chess.D4,))
    b, check = line(fen, "Rh1+")
    assert f.offered_material(b, check[0]).points == 0


def test_king_zone_after_the_greek_gift():
    b, moves = line(GREEK_GIFT, "Bxh7+", "Kxh7")
    castled = f.king_zone(b, chess.BLACK)
    assert castled["square"] == "g8"
    assert castled["shield_pawns"] == ["f7", "g7", "h7"]
    assert castled["open_files"] == []

    b.push(moves[0])
    b.push(moves[1])
    exposed = f.king_zone(b, chess.BLACK)
    assert exposed["square"] == "h7"
    assert exposed["shield_pawns"] == []
    assert exposed["open_files"] == ["h"]
    assert exposed["in_check"] is False


# The tool


@pytest.fixture
def reg():
    test_registry = ToolRegistry()
    test_registry.register(registry.get("position_features"))
    return test_registry


async def test_tool_without_a_move(reg):
    result = await reg.call(
        "position_features", {"fen": RUY_D6}, TurnContext.start(initial_fen=RUY_D6)
    )
    assert result.ok, result.error
    out = result.output
    assert out["features"]["position"]["pos"] == 1
    assert out["features"]["material"]["balance"] == 0
    assert out["features"]["pins_and_skewers"][0]["front"]["square"] == "c6"
    assert out["move"] is out["after"] is out["changes"] is None


async def test_tool_with_a_move(reg):
    result = await reg.call(
        "position_features",
        {"fen": AFTER_E4_D5, "move": "d1g4"},
        TurnContext.start(initial_fen=AFTER_E4_D5),
    )
    assert result.ok, result.error
    out = result.output
    assert out["move"]["san"] == "Qg4"
    assert out["after"]["position"]["pos"] == 2
    assert out["after"]["position"]["side_to_move"] == "black"
    assert out["changes"]["left_hanging"][0]["square"] == "g4"
    assert "Bxg4" in [c["move"] for c in out["after"]["winning_captures"]]


async def test_tool_rejects_an_illegal_move(reg):
    result = await reg.call("position_features", {"fen": START, "move": "Nf6"}, TurnContext())
    assert result.error.code == "illegal_move"
