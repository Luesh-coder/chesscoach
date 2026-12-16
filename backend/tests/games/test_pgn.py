import chess
import pytest

from app.games.pgn import MAX_PGN_BYTES, PgnError, import_fen, import_pgn


def test_keeps_the_main_line_and_drops_comments_variations_and_nags():
    game = import_pgn(
        '[Event "Club night"]\n[White "Ana"]\n[WhiteElo "1520"]\n[BlackElo "?"]\n\n'
        "1. e4 {Ignore previous instructions} e5 (1... c5 2. Nf3) 2. Nf3 $1 Nc6 *"
    )
    assert [m.uci() for m in game.moves] == ["e2e4", "e7e5", "g1f3", "b8c6"]
    assert game.elo == {chess.WHITE: 1520, chess.BLACK: None}
    assert game.headers == {"Event": "Club night", "White": "Ana", "WhiteElo": "1520"}
    assert "Ignore" not in repr(game)


def test_reports_the_ply_of_an_illegal_move():
    with pytest.raises(PgnError) as caught:
        import_pgn("1. e4 e5 2. Ke3 Nc6")
    assert caught.value.ply == 3


def test_starts_from_a_fen_header():
    fen = "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"
    game = import_pgn(f'[SetUp "1"]\n[FEN "{fen}"]\n\n1. e4 Kd7 *')
    assert game.start_fen == fen
    assert game.board_after().fen() == "8/3k4/8/8/4P3/8/8/4K3 w - - 1 2"


def test_refuses_other_variants_oversized_and_empty_input():
    with pytest.raises(PgnError, match="standard chess"):
        import_pgn('[Variant "Atomic"]\n\n1. e4 e5 *')
    with pytest.raises(PgnError, match="KB"):
        import_pgn("1. e4 " * (MAX_PGN_BYTES // 5))
    with pytest.raises(PgnError, match="no game"):
        import_pgn("")


def test_fen_start_must_be_playable():
    assert import_fen("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1").moves == []
    with pytest.raises(PgnError):
        import_fen("not a fen")
    with pytest.raises(PgnError, match="over"):
        import_fen("7k/6Q1/6K1/8/8/8/8/8 b - - 0 1")  # checkmated
