"""A finished game's review: phases, accuracy, tactics, notes and the game Elo."""

import chess
import pytest

from app.games.play import GameView
from app.games.review import build_review, letter, move_accuracy, tactic
from app.games.strength import (
    EASY_PLIES,
    FEWEST_MOVES,
    HALVES_EVERY,
    LOSS_AT_1500,
    STEP,
    STRONGEST,
    WEAKEST,
    GameElo,
    counted_loss,
    game_elo,
)
from app.models import Game, GameMove
from app.tools.engine.winpct import classify

# White's knight can fork king and queen: Nd5+, then Nxb6.
FORK = "8/4k3/1q6/8/8/2N5/4P3/4K3 w - - 0 1"
FORK_LINE = ["Nd5+", "Kd6", "Nxb6"]


def judgement(board: chess.Board, san: str, **given) -> dict:
    """What evaluate_move says of ``san``, by default the best move of an even game. ``given``:
    before, after (the mover's win%), best_line, refutation, alternative, missed_mate, mate (the
    mover's, before the move)."""
    win, left = given.get("before", 50.0), given.get("after", given.get("before", 50.0))
    best_line = given.get("best_line", [san])
    is_best = best_line[0] == san
    after = board.copy()
    after.push_san(san)
    alternative = {"move": "x", "mover_win_pct": given.get("alternative", 45.0), "line": []}
    sign = 1 if board.turn == chess.WHITE else -1
    mate = given.get("mate")
    missed_mate = given.get("missed_mate", False)
    return {
        "position": {"pos": 1, "fen": board.fen()},
        "position_after": {"pos": 2, "fen": after.fen()},
        "move": san,
        "classification": classify(win - left, is_best=is_best, missed_mate=missed_mate),
        "is_best": is_best,
        "only_move": False,
        "missed_mate": missed_mate,
        "mover_win_pct_before": win,
        "mover_win_pct_after": left,
        "win_pct_drop": win - left,
        "eval_before": {"mate": mate and sign * mate},
        "eval_after": {"mate": None},
        "best_move": best_line[0],
        "best_line": best_line,
        "alternative": alternative if given.get("alternative", 45.0) is not None else None,
        "refutation": given.get("refutation"),
    }


def view(moves, start_fen=chess.STARTING_FEN, user_color="white", result="1-0") -> GameView:
    """A game of ``moves``: SAN, or (SAN, what the engine said), or (SAN, None) when unrated."""
    game = Game(
        source="play", start_fen=start_fen, user_color=user_color, opponent_rating=1000,
        result=result, termination="checkmate",
    )  # fmt: skip
    board, rows = chess.Board(start_fen), []
    for ply, entry in enumerate(moves, 1):
        san, given = entry if isinstance(entry, tuple) else (entry, {})
        said = None if given is None else judgement(board, san, **given)
        mover = "white" if board.turn == chess.WHITE else "black"
        rows.append(
            GameMove(
                ply=ply, uci=board.parse_san(san).uci(), san=san, fen_before=board.fen(),
                by="user" if mover == user_color else "coach",
                evaluation=said, classification=said and said["classification"],
            )
        )  # fmt: skip
        board.push_san(san)
    return GameView(game=game, moves=rows)


def grades(review, side="user"):
    return review.sides[side]["grades"]


def shuffle(plies):
    return [("Nf3", "Nf6", "Ng1", "Ng8")[i % 4] for i in range(plies)]


# Accuracy, letters and phases


def test_accuracy_falls_with_the_win_pct_given_up():
    assert move_accuracy(0) == pytest.approx(100, abs=0.01)
    assert move_accuracy(5) == pytest.approx(79.8, abs=0.1)
    assert move_accuracy(100) == 0
    assert [letter(s, ((95, "A"), (88, "B"))) for s in (95, 94.9, 88, 0)] == ["A", "B", "B", "F"]


def test_the_opening_is_the_first_twelve_moves_of_a_side():
    moves = [(san, {"after": 30.0} if ply > 24 else {}) for ply, san in enumerate(shuffle(30), 1)]
    review = build_review(view(moves))
    for side in ("user", "other"):
        assert grades(review, side)["opening"]["score"] == 100
        assert grades(review, side)["moves"]["score"] < 100
        assert grades(review, side)["endgame"]["reason"] == "not_reached"


def test_a_game_from_another_position_has_no_opening_and_may_start_in_the_endgame():
    review = build_review(view(["Kd1", "Kd7", "Kc1", "Kc7", "Kc2"], start_fen=FORK))
    assert grades(review)["opening"]["reason"] == "custom_start"
    assert (grades(review)["endgame"]["grade"], grades(review)["endgame"]["score"]) == ("A", 100)
    assert grades(review, "other")["endgame"]["reason"] == "too_few_moves"
    assert review.opening is None


def test_the_opening_is_named_by_its_position():
    assert build_review(view(["e4", "c5", "Nf3"])).opening.name.startswith("Sicilian Defense")
    # The Queen's Gambit by another move order.
    assert "Queen's Gambit" in build_review(view(["c4", "d5", "d4"])).opening.name


def test_unrated_moves_are_skipped_and_counted():
    review = build_review(view([("e4", {"after": 40.0}), "e5", ("Nf3", None), ("Nc6", None)]))
    assert review.unrated == 2 and set(review.judged) == {1, 2}
    assert review.sides["user"]["accuracy"] == round(move_accuracy(10), 1)
    empty = build_review(view([("e4", None)]))
    assert empty.sides["user"]["accuracy"] is None
    assert grades(empty)["moves"]["reason"] == "no_moves"


# Tactics


def first_tactic(moves, **kwargs):
    review = build_review(view(moves, **kwargs))
    return tactic(review.judged[max(review.judged)]), review


def test_a_fork_is_found_or_missed():
    line = {"before": 90.0, "best_line": FORK_LINE}
    assert first_tactic([("Nd5+", line)], start_fen=FORK)[0] == "found"
    missed, review = first_tactic(
        [("Kd1", line | {"after": 10.0, "refutation": ["Qb3+"]})], start_fen=FORK
    )
    assert missed == "missed"
    [moment] = review.moments
    assert moment["note"] == "[[move:Nd5+|pos:1]] wins a queen."
    assert moment["label"] == "1. Kd1" and moment["classification"] == "blunder"
    assert [s["san"] for s in moment["better_line"]["steps"]] == FORK_LINE
    assert moment["better_line"]["steps"][2]["note"] == "The point of the line: it wins a queen."
    assert [s["san"] for s in moment["punish_line"]["steps"]] == ["Kd1", "Qb3+"]
    assert review.positions[1] == moment["fen"] == FORK


def test_a_bad_move_allows_a_tactic():
    said = {
        "before": 40.0,
        "after": 5.0,
        "best_line": ["Kf1"],
        "refutation": ["Qa5+", "Kf1", "Qxa4"],
    }
    allowed, review = first_tactic([("Na4", said)], start_fen=FORK)
    assert allowed == "allowed"
    assert review.moments[0]["note"] == (
        "[[move:Kf1|pos:1]] was stronger. After your move, [[move:Qa5+|pos:2]] wins a knight."
    )


def test_what_is_not_a_tactical_chance():
    # Taking back is no find, nor is winning more in a game already won, nor the only legal move.
    recapture = ["e4", "d5", "exd5", ("Qxd5", {"best_line": ["Qxd5", "Nc3"]})]
    assert first_tactic(recapture)[0] is None
    line = {"best_line": FORK_LINE}
    assert first_tactic([("Nd5+", line | {"before": 97.0})], start_fen=FORK)[0] is None
    assert first_tactic([("Nd5+", line | {"alternative": None})], start_fen=FORK)[0] is None
    # A slip with nothing tactical about it.
    quiet = {"after": 42.0, "best_line": ["e4"], "refutation": ["d5"]}
    assert first_tactic([("a3", quiet)])[0] is None


def test_a_missed_mate_counts_even_when_little_is_lost():
    said = {"before": 100.0, "after": 97.5, "best_line": ["Ra8#"], "mate": 1, "missed_mate": True}
    back_rank = "6k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1"
    missed, review = first_tactic([("Ra7", said)], start_fen=back_rank)
    assert missed == "missed"
    assert review.moments[0]["note"] == "[[move:Ra8#|pos:1]] is checkmate."


def test_the_tactics_grade_needs_a_few_chances():
    found = ("Nd5+", {"before": 90.0, "best_line": FORK_LINE})
    review = build_review(view([found], start_fen=FORK))
    assert grades(review)["tactics"] == {
        "grade": None, "score": None, "reason": "too_few_chances",
        "found": 1, "missed": 0, "allowed": 0,
    }  # fmt: skip
    # Three chances for White, going back and forth, and one slip that has nothing to do with it.
    miss = {"before": 90.0, "after": 10.0, "best_line": FORK_LINE, "refutation": ["Kf8"]}
    moves = [("Kd1", miss), "Kf8", ("Kd2", {"after": 30.0, "best_line": ["Kc2"]}), "Ke7"]
    moves += [("Kd1", miss), "Kf8", "Ke1", "Ke7", found]
    tactics = grades(build_review(view(moves, start_fen=FORK)))["tactics"]
    assert (tactics["found"], tactics["missed"], tactics["allowed"]) == (1, 2, 0)
    assert (tactics["score"], tactics["grade"]) == (33, "D")


def test_only_the_players_mistakes_are_listed():
    slip = {"after": 38.0, "refutation": None}
    moves = [("e4", slip | {"best_line": ["d4"]}), ("e5", slip | {"best_line": ["c5"]})]
    assert [m["label"] for m in build_review(view(moves)).moments] == ["1. e4"]
    black = build_review(view(moves, user_color="black"))
    assert [m["label"] for m in black.moments] == ["1... e5"]
    assert black.moments[0]["punish_line"] is None


# The game Elo


def test_only_moves_with_something_to_decide_count_towards_the_elo():
    assert counted_loss(50.0, 7.0, forced=False) == 7.0
    assert counted_loss(50.0, 7.0, forced=True) is None
    assert counted_loss(97.0, 7.0, forced=False) is None
    assert counted_loss(3.0, 1.0, forced=False) is None


def test_the_first_moves_dont_count_towards_the_elo_unless_the_game_starts_later():
    def elo(plies, **kwargs):
        return build_review(view(shuffle(plies), **kwargs)).sides["user"]["elo"]

    assert elo(EASY_PLIES + 2 * FEWEST_MOVES - 2) == {"low": None, "high": None}
    assert elo(EASY_PLIES + 2 * FEWEST_MOVES)["high"] == STRONGEST
    later = chess.STARTING_FEN.replace("0 1", "0 9")
    assert elo(2 * FEWEST_MOVES, start_fen=later)["high"] == STRONGEST


def middle(elo):
    return (elo.low + elo.high) / 2


def test_the_elo_rises_as_less_is_lost():
    assert middle(game_elo([LOSS_AT_1500] * 30)) == pytest.approx(1500, abs=STEP)
    weaker = game_elo([2 * LOSS_AT_1500] * 100)
    assert middle(weaker) == pytest.approx(1500 - HALVES_EVERY, abs=STEP)
    ranges = [game_elo([loss / 10] * 30) for loss in range(100, 0, -1)]
    for ends in ([r.low for r in ranges], [r.high for r in ranges]):
        assert ends == sorted(ends)
    # More moves, a narrower range.
    short, long = game_elo([LOSS_AT_1500] * 15), game_elo([LOSS_AT_1500] * 60)
    assert long.high - long.low < short.high - short.low


def test_the_elo_stays_on_the_scale_and_needs_enough_moves():
    top, bottom = game_elo([0.0] * 30), game_elo([40.0] * 30)
    assert (top.low, top.high) == (STRONGEST, STRONGEST)
    assert (bottom.low, bottom.high) == (WEAKEST, WEAKEST)
    assert game_elo([1.0] * (FEWEST_MOVES - 1)) == GameElo()
