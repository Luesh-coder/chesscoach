"""The claim checker against texts a model might write."""

import pytest

from app.coach.claims import Facts, check, strip_tags
from app.coach.deep import Walkthrough, subjects
from app.coach.levels import Level

J7 = "r1bq1rk1/pppn1ppp/4p3/3pP3/1b1P4/2NB1N2/PPP2PPP/R2QK2R w KQ - 0 8"  # Bxh7+ is on
AFTER_BXH7 = "r1bq1rk1/pppn1ppB/4p3/3pP3/1b1P4/2N2N2/PPP2PPP/R2QK2R b KQ - 0 8"
OUTPUT = {
    "position": {"pos": 1, "fen": J7, "side_to_move": "white"},
    "move": "Bxh7+",
    "verdict": {
        "classification": "brilliant",
        "mover_win_pct_before": 61.2,
        "mover_win_pct_after": 84.3,
        "is_best": True,
        "only_move": False,
    },
    "sacrifice": {"points": 3},
    "line": [
        {
            "ply": 1,
            "move": "Bxh7+",
            "position": {"pos": 1},
            "only_move": False,
            "is_best": True,
            "motifs": ["sacrifice"],
        },
        {
            "ply": 2,
            "move": "Kxh7",
            "position": {"pos": 2},
            "only_move": True,
            "is_best": True,
            "motifs": [],
        },
        {
            "ply": 3,
            "move": "Ng5+",
            "position": {"pos": 3},
            "only_move": True,
            "is_best": True,
            "motifs": ["skewer", "fork"],
        },
    ],
    "conversion": {"with_move": 84.3, "without_move": 52.0},
}
POSITIONS = {
    1: J7,
    2: AFTER_BXH7,
    3: "r1bq1r2/pppn1ppk/4p3/3pP3/1b1P4/2N2N2/PPP2PPP/R2QK2R w KQ - 0 9",
}


@pytest.fixture
def facts():
    return Facts.from_outputs(POSITIONS, [OUTPUT])


def codes(text, facts):
    return sorted(p.code for p in check(text, facts))


@pytest.mark.parametrize(
    "text",
    [
        "[[move:Bxh7+|pos:1]] gives up the bishop and lifts you from 61.2% to 84.3%.",
        "It is the best move: [[move:Bxh7+|pos:1]].",
        "After [[move:Kxh7|pos:2]], [[move:Ng5+|pos:3]] is the only move, and a skewer.",
        "The sacrifice works because the knight on g5 and the queen join the attack (84%).",
        "Without it you would be at 52%. Plain pawn moves such as e4 or h3 need no tag.",
        "Checks and threats matter: the king on h7 has nowhere safe.",
    ],
)
def test_supported_texts_pass(text, facts):
    assert check(text, facts) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[[move:Bxh7|pos:9]] wins.", ["unknown_position"]),
        ("[[move:Qxh7+|pos:1]] wins.", ["illegal_move"]),
        ("[[move:Bxh7+ pos 1]] wins.", ["bad_tag"]),
        ("Bxh7+ wins.", ["untagged_move"]),
        ("Then Ng5+ and Qh5 follow.", ["untagged_move", "untagged_move"]),
        ("You castle with O-O first.", ["untagged_move"]),
        ("Taking with dxe5 is worse.", ["untagged_move"]),
        ("[[move:Bxh7+|pos:1]] takes you to 91%.", ["unsupported_pct"]),
        ("[[move:Ng5+|pos:3]] is a fork.", ["unclaimable_motif"]),  # reported, not trusted
        ("[[move:Bxh7+|pos:1]] sets up a pin.", ["unclaimable_motif"]),
        ("[[move:Ng5+|pos:3]] skewers king and queen.", []),
        ("[[move:Bxh7+|pos:1]] sets up a skewer.", []),  # reported this turn: allowed
        ("[[move:Bxh7+|pos:1]] is forced.", ["only_move"]),
        ("[[move:Bxh7+|pos:1]] creates a discovered attack.", ["unclaimable_motif"]),
        ("It leaves the knight hanging.", ["unclaimable_motif"]),
        ("This is mate in three.", ["unreported_motif"]),
        ("[[move:Bxh7+|pos:1]] is the only move.", ["only_move"]),
        ("[[move:Kxh7|pos:2]] is forced, but the best move was [[move:Kh8|pos:2]].", ["best_move"]),
        ("The best move here is unclear.", ["best_move"]),
    ],
)
def test_unsupported_claims_are_caught(text, expected, facts):
    assert codes(text, facts) == expected


@pytest.mark.parametrize(
    "text",
    [
        "[[move:Bxh7+|pos:1]] keeps 84.3%; the next best move only 52%.",
        "[[move:Bxh7+|pos:1]] keeps 84.3%, against 52% for the second-best move.",
    ],
)
def test_the_next_best_move_is_an_alternative_not_a_claim(text, facts):
    assert check(text, facts) == []


def test_a_claim_goes_with_the_move_tagged_in_its_own_clause(facts):
    # The nearest tag in the sentence is Bxh7+, but the claim's clause is about Ng5+.
    text = (
        "[[move:Ng5+|pos:3]] brings the knight in with tempo and is the only move, "
        "while [[move:Bxh7+|pos:1]] came first."
    )
    assert check(text, facts) == []


NG5 = (3, "Ng5+")  # marked as the only move
BXH7 = (1, "Bxh7+")  # the best move, but not the only one
IT_THEN_ALT = "It is the only move: the alternative [[move:Bxh7+|pos:1]] does less."


@pytest.mark.parametrize(
    ("text", "subject", "expected"),
    [
        # "It" and "this" stand for the move the text is about.
        (IT_THEN_ALT, NG5, []),
        ("This was again the only good move.", NG5, []),
        ("The engine marks it as the best move.", BXH7, []),
        ("[[move:Ng5+|pos:3]] comes in, and it is the only move that keeps 84.3%.", NG5, []),
        # ... and the claim must still be true of it.
        ("This was the only good move.", BXH7, ["only_move"]),
        # Without a subject, the nearest tag in the sentence (the alternative) decides.
        (IT_THEN_ALT, None, ["only_move"]),
        # These stay strict: a tag in the clause, a negation, the other side, replies, "forced".
        ("[[move:Bxh7+|pos:1]] is the only move.", NG5, ["only_move"]),
        ("It isn't the only move.", NG5, ["only_move"]),
        ("Black's only move is to take.", NG5, ["only_move"]),
        ("It is the only reply.", NG5, ["only_move"]),
        ("It is forced.", NG5, ["only_move"]),
    ],
)
def test_a_pronoun_claim_is_about_the_texts_own_move(text, subject, expected, facts):
    assert sorted(p.code for p in check(text, facts, subject)) == expected


def test_each_part_of_a_narration_is_about_its_own_move():
    walk = Walkthrough(
        game_ply=1,
        analysis={"position": {"pos": 1}, "move": "Bxh7+", "line": OUTPUT["line"]},
        positions=POSITIONS,
        steps=[],
        role="user",
        level=Level(rating=1400, band="intermediate"),
    )
    assert subjects(walk) == {
        "headline": BXH7,
        "takeaway": BXH7,
        "step:1": BXH7,
        "step:2": (2, "Kxh7"),
        "step:3": NG5,
    }


def test_a_percentage_within_a_point_of_a_tool_number_passes(facts):
    assert check("You go from 61% to 85%.", facts) == []
    assert codes("You go from 63% to 85%.", facts) == ["unsupported_pct"]


def test_a_theme_must_have_been_reported_this_turn():
    facts = Facts.from_outputs(POSITIONS, [{"line": [{"motifs": ["sacrifice"]}]}])
    assert codes("It ends with a skewer.", facts) == ["unreported_motif"]


def test_back_rank_mate_is_one_claim_not_two():
    facts = Facts.from_outputs({}, [{"line": [{"motifs": ["backRankMate"]}]}])
    assert check("It ends in a back-rank mate.", facts) == []


def test_mate_reported_by_the_engine_is_claimable():
    facts = Facts.from_outputs(
        {}, [{"lines": [{"eval": {"mate": 3, "win_pct": {"white": 100.0}}}]}]
    )
    assert check("White has a forced mate.", facts) == []


def test_old_answers_lose_their_stale_position_ids():
    assert strip_tags("[[move:Bxh7+|pos:1]] then [[move:Kxh7|pos:2]].") == "Bxh7+ then Kxh7."


START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
AFTER_A3 = "rnbqkbnr/pppppppp/8/8/8/P7/1PPPPPPP/RNBQKBNR b KQkq - 0 1"


def test_engine_lines_are_collected_from_every_tool_that_gives_one(facts):
    analysed = {"position": {"pos": 1}, "lines": [{"move": "e4", "pv": ["e4", "e5", "Nf3"]}]}
    evaluated = {
        "position": {"pos": 1},
        "position_after": {"pos": 2},
        "move": "a3",
        "best_line": ["e4", "e5"],
        "alternative": {"move": "d4", "line": ["d4", "d5"]},
        "refutation": ["e5"],
    }
    start = Facts.from_outputs({1: START, 2: AFTER_A3}, [analysed, evaluated])
    assert start.lines == {
        (1, ("e4", "e5", "Nf3")),
        (1, ("e4", "e5")),
        (1, ("d4", "d5")),
        (1, ("a3", "e5")),
        (2, ("e5",)),
    }
    # deep_analysis: the line from each of its plies.
    assert facts.lines == {
        (1, ("Bxh7+", "Kxh7", "Ng5+")),
        (2, ("Kxh7", "Ng5+")),
        (3, ("Ng5+",)),
    }


def test_a_line_must_follow_the_start_of_an_engine_line_from_its_position(facts):
    assert facts.supports_line(1, ["Bxh7+", "Kxh7", "Ng5+"])
    assert facts.supports_line(1, ["Bxh7", "Kxh7"])  # check marks may be left off
    assert facts.supports_line(2, ["Kxh7"])
    assert not facts.supports_line(1, ["Ng5"])  # legal, but not the engine's line
    assert not facts.supports_line(1, ["Bxh7+", "Kxh7", "Ng5+", "Kg8"])  # past its end
    assert not facts.supports_line(2, ["Bxh7+"])  # another position
    assert not facts.supports_line(9, ["Bxh7+"])  # no such position
    assert not facts.supports_line(1, ["Qxh7"])  # illegal
    assert not facts.supports_line(1, [])
