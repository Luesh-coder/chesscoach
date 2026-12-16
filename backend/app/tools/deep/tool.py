"""The ``deep_analysis`` tool: why a good move works, ply by ply, in one call.

The engine work, all through the deep-analysis search limit (``line.limited``):

1. In parallel: ``judge_move`` (the same searches as ``evaluate_move``, so the verdict matches
   what the user was shown), a multipv-3 search after the move for the defender's options, and
   a "threat" search: the mover to move again after the move, unless it gives check.
2. ``build_line`` walks and checks the line after the best defence.
3. ``detect`` names the motifs along it, and ``story.tell`` reads the conversion, the payoff and
   the key moments.

Deterministic, so the result is cached like the other engine tools.
"""

from __future__ import annotations

import asyncio
from typing import Literal

import chess

from app.tools.context import TurnContext
from app.tools.deep import story as story_module
from app.tools.deep.line import EvaluatedLine, Search, build_line, limited, search
from app.tools.engine import winpct
from app.tools.engine.judge import JUDGE_DEPTH, judge_move
from app.tools.engine.pool import get_engine_pool
from app.tools.engine.tools import (
    AlternativeOut,
    Evaluation,
    SacrificeOut,
    alternative_out,
    game_over_error,
    sacrifice_out,
    san_line,
)
from app.tools.features import KingZone, color_name
from app.tools.motifs import detect
from app.tools.registry import registry
from app.tools.schemas import (
    FEN,
    MoveText,
    PositionRef,
    SideToMove,
    ToolInput,
    ToolInputError,
    ToolOutput,
    parse_move,
    side_to_move,
)

DEFENCES = 3


class DeepAnalysisInput(ToolInput):
    fen: FEN
    move: MoveText


class Verdict(ToolOutput):
    classification: winpct.Classification
    is_best: bool
    only_move: bool
    mover_win_pct_before: float  # with best play from ``position``
    mover_win_pct_after: float  # after the move: the same numbers as evaluate_move
    alternative: AlternativeOut | None  # the strongest move other than the one played


class ThreatOut(ToolOutput):
    move: str  # SAN, as if the mover could move again right after the move
    mover_win_pct: float  # if the defender ignored it
    line: list[str]


class DefenceOut(ToolOutput):
    move: str  # SAN, from position_after
    mover_win_pct: float
    accepts: bool | None  # takes the sacrificed material; None when nothing was sacrificed
    line: list[str]  # SAN from position_after


class PlyOut(ToolOutput):
    ply: int  # 1 is the move analysed
    move: str  # SAN
    uci: str
    by: SideToMove
    position: PositionRef  # before the move: cite it as [[move:<move>|pos:<id>]]
    mover_win_pct: float  # after the move, for the player of ply 1
    eval: str | None  # after the move, White's point of view; None if the move ends the game
    material: int  # the ply-1 player's balance after the move, relative to before ply 1
    is_best: bool  # the engine's first choice here
    only_move: bool | None  # on the ply-1 player's moves: every other move is 10+ points worse
    alternative: AlternativeOut | None  # on the ply-1 player's moves: the strongest other move
    motifs: list[str]  # themes created by this move (see key_moments for details)


class ConversionOut(ToolOutput):
    with_move: float
    without_move: float | None
    if_accepted: float | None
    if_declined: float | None
    end_of_line: float
    material_low: int
    material_end: int


class PayoffOut(ToolOutput):
    ply: int
    kind: story_module.PayoffKind
    material: int


class KeyMomentOut(ToolOutput):
    ply: int
    kind: story_module.MomentKind
    by: SideToMove
    summary: str


class DefenderKing(ToolOutput):
    before: KingZone
    after_reply: KingZone
    end_of_line: KingZone


class DeepAnalysisOutput(ToolOutput):
    position: PositionRef
    position_after: PositionRef
    move: str  # SAN
    uci: str
    mover: SideToMove
    verdict: Verdict
    sacrifice: SacrificeOut | None
    threat: ThreatOut | None
    defences: list[DefenceOut]
    line: list[PlyOut]
    ends_in: Literal["checkmate", "stalemate"] | None
    conversion: ConversionOut
    payoff: PayoffOut | None
    key_moments: list[KeyMomentOut]
    defender_king: DefenderKing
    depth: int | None
    spliced: int
    extended: int
    truncated: bool


@registry.tool(timeout_s=30, cacheable=True)
async def deep_analysis(args: DeepAnalysisInput, ctx: TurnContext) -> DeepAnalysisOutput:
    """Walk through why a good move works, as a teacher would: use it when the user asks to
    go deeper into a move, above all one evaluate_move rated brilliant. One call returns:
    - verdict: the same classification and win% as evaluate_move, and 'alternative', the
      strongest other move;
    - sacrifice: what the move gives up; threat: what it threatens if ignored;
    - defences: the opponent's three best replies, each with 'accepts' (takes the sacrifice);
    - line: the best line, ply 1 being the move itself, every move checked by the engine; each
      ply has the mover's win%, 'material' (the mover's balance relative to before the move),
      'only_move' on the mover's plies, and the motifs it creates;
    - conversion: the win% story: with_move vs without_move (the strongest other move),
      if_accepted / if_declined, end_of_line, and the material low and end. The engine's line
      keeps win% nearly flat; the swing is against the alternatives;
    - payoff: where the material comes back (or mate), or null when the compensation lasts
      beyond the line; key_moments: the facts to narrate, in order; defender_king: how exposed
      the opponent's king is before, after the reply and at the end.
    Win% fields are for the player who made the move ('mover'); evals are from White's point of
    view. Each position is searched separately, and in sharp lines a deeper search often finds
    more: the line's numbers can sit several points above the verdict's (84% for the move, 91%
    from the reply on). Quote the verdict for the move itself and the line for the trend. Cite
    moves in 'line' with their ply's position id. Slow (several seconds): call it once per
    move. Only for good moves: an inaccuracy or worse returns 'not_a_good_move' (use
    evaluate_move's refutation instead)."""
    board = chess.Board(args.fen)
    if (error := game_over_error(board)) is not None:
        raise error
    move = parse_move(board, args.move)
    analyser = limited(get_engine_pool())
    after = board.copy(stack=False)
    after.push(move)

    in_play = not after.is_game_over()
    threat_board = _threat_board(after) if in_play else None
    async with asyncio.TaskGroup() as tasks:
        judging = tasks.create_task(judge_move(analyser, board, move, depth=JUDGE_DEPTH))
        replies = tasks.create_task(search(analyser, after, multipv=DEFENCES)) if in_play else None
        threat_search = (
            tasks.create_task(search(analyser, threat_board)) if threat_board is not None else None
        )
    judgement = judging.result()
    if judgement.classification in winpct.BAD_MOVES:
        raise ToolInputError(
            "not_a_good_move",
            f"{board.san(move)} is {_article(judgement.classification)} "
            f"{judgement.classification}: deep analysis explains good moves; use evaluate_move's "
            "refutation to show what goes wrong",
            classification=judgement.classification,
        )
    first: Search | None = replies.result() if replies is not None else None
    threat: story_module.Threat | None = None
    if threat_search is not None and threat_board is not None:
        found = threat_search.result()
        threat = story_module.Threat(
            board=threat_board,
            move=found.best_pv[0],
            pv=found.best_pv,
            mover_win_pct=round(winpct.win_pct(found.best_score.pov(judgement.mover)), 1),
        )

    line = await build_line(analyser, judgement, first)
    moves = [ply.move for ply in line.plies]
    # When the defender loses material in the winning line, that is the payoff, not a sacrifice:
    # the opponent rarely has a better way to lose it.
    motifs = [
        m for m in detect(board, moves) if not (m.theme == "sacrifice" and m.by != judgement.mover)
    ]
    defences = story_module.defences_from(judgement, first.lines if first else [])
    told = story_module.tell(judgement, defences, threat, line, motifs)
    return _output(judgement, defences, threat, line, motifs, told)


def _threat_board(after: chess.Board) -> chess.Board | None:
    """``after`` with the mover to move again, if that is a legal position (not after a check)."""
    if after.is_check():
        return None
    passed = after.copy(stack=False)
    passed.push(chess.Move.null())
    fresh = chess.Board(passed.fen())  # no move stack: the engine gets a plain FEN
    return fresh if fresh.is_valid() and not fresh.is_game_over() else None


def _article(label: str) -> str:
    return "an" if label[0] in "aeiou" else "a"


def _output(
    judgement,
    defences: list[story_module.Defence],
    threat: story_module.Threat | None,
    line: EvaluatedLine,
    motifs,
    told: story_module.Story,
) -> DeepAnalysisOutput:
    board, move, after = judgement.board, judgement.move, judgement.after
    themes_by_ply: dict[int, list[str]] = {}
    for motif in motifs:
        themes_by_ply.setdefault(motif.ply, [])
        if motif.theme not in themes_by_ply[motif.ply]:
            themes_by_ply[motif.ply].append(motif.theme)

    plies = []
    for ply, material in zip(line.plies, told.material, strict=True):
        alternative = None
        if ply.alternative is not None:
            alternative = AlternativeOut(
                move=ply.board.san(ply.alternative.move),
                mover_win_pct=ply.alternative.mover_win_pct,
                line=san_line(ply.board, ply.alternative.pv),
            )
        plies.append(
            PlyOut(
                ply=ply.ply,
                move=ply.board.san(ply.move),
                uci=ply.move.uci(),
                by=side_to_move(ply.board),
                position=PositionRef.from_board(ply.board),
                mover_win_pct=ply.mover_win_pct,
                eval=None
                if ply.score_after is None
                else Evaluation.from_score(ply.score_after).text,
                material=material,
                is_best=ply.is_best,
                only_move=ply.only_move,
                alternative=alternative,
                motifs=themes_by_ply.get(ply.ply, []),
            )
        )

    final = line.plies[-1].after
    conversion = told.conversion
    return DeepAnalysisOutput(
        position=PositionRef.from_board(board),
        position_after=PositionRef.from_board(after),
        move=board.san(move),
        uci=move.uci(),
        mover=side_to_move(board),
        verdict=Verdict(
            classification=judgement.classification,
            is_best=judgement.is_best,
            only_move=judgement.only_move,
            mover_win_pct_before=judgement.mover_win_pct_before,
            mover_win_pct_after=judgement.mover_win_pct_after,
            alternative=alternative_out(judgement),
        ),
        sacrifice=sacrifice_out(judgement.sacrifice),
        threat=None
        if threat is None
        else ThreatOut(
            move=threat.board.san(threat.move),
            mover_win_pct=threat.mover_win_pct,
            line=san_line(threat.board, threat.pv),
        ),
        defences=[
            DefenceOut(
                move=after.san(d.move),
                mover_win_pct=d.mover_win_pct,
                accepts=d.accepts,
                line=san_line(after, d.pv),
            )
            for d in defences
        ],
        line=plies,
        ends_in="checkmate"
        if final.is_checkmate()
        else "stalemate"
        if final.is_stalemate()
        else None,
        conversion=ConversionOut(
            with_move=conversion.with_move,
            without_move=conversion.without_move,
            if_accepted=conversion.if_accepted,
            if_declined=conversion.if_declined,
            end_of_line=conversion.end_of_line,
            material_low=conversion.material_low,
            material_end=conversion.material_end,
        ),
        payoff=None
        if told.payoff is None
        else PayoffOut(ply=told.payoff.ply, kind=told.payoff.kind, material=told.payoff.material),
        key_moments=[
            KeyMomentOut(ply=m.ply, kind=m.kind, by=color_name(m.by), summary=m.summary)
            for m in told.key_moments
        ],
        defender_king=DefenderKing(**told.defender_king),
        depth=judgement.depth,
        spliced=line.spliced,
        extended=line.extended,
        truncated=line.truncated,
    )
