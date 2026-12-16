"""The claim checker against texts a model might write."""

import pytest

from app.coach.claims import Facts, check, strip_tags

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
