"""Engine tools: ``analyze_position`` and ``evaluate_move``.

Conventions, chosen so the model can't misread whose advantage a number describes:

* Evaluations are in standard notation from White's point of view (``"+1.24"``, ``"#-2"``),
  and win% is given for both sides.
* In ``evaluate_move``, fields about the player who moved start with ``mover_``.
* Lines are SAN, at most ``MAX_PV_PLIES`` long. ``best_line`` starts at ``position`` and
  ``refutation`` at ``position_after``; both positions get pos ids for move citations.
"""

from __future__ import annotations

from collections.abc import Sequence

import chess
import chess.engine
from pydantic import Field

from app.tools.context import TurnContext
from app.tools.engine import winpct
from app.tools.engine.judge import JUDGE_DEPTH, Judgement, judge_move, main_line
from app.tools.engine.pool import get_engine_pool
from app.tools.features import Sacrifice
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

DEFAULT_DEPTH = 18
MIN_DEPTH = 8
MAX_DEPTH = 20  # depth 22 took 4-9 s at multipv 3-5 for little coaching value
EVALUATE_DEPTH = JUDGE_DEPTH
MAX_PV_PLIES = 8
TOOL_TIMEOUT_S = 10.0


# Shared models


class WinPct(ToolOutput):
    white: float
    black: float


class Evaluation(ToolOutput):
    text: str  # "+1.24", "-0.30", "0.00", "#3" (White mates in 3), "#-2" (Black mates in 2)
    cp: int | None  # centipawns, White's point of view; None for mates
    mate: int | None  # moves to mate: positive when White mates
    win_pct: WinPct

    @classmethod
    def from_score(cls, score: chess.engine.PovScore) -> Evaluation:
        white = score.white()
        white_pct = round(winpct.win_pct(white), 1)
        mate = white.mate()
        if white.is_mate():
            cp = None
            text = f"#{mate}"
        else:
            cp = white.score()
            assert cp is not None
            text = "0.00" if cp == 0 else f"{cp / 100:+.2f}"
        return cls(
            text=text,
            cp=cp,
            mate=mate,
            win_pct=WinPct(white=white_pct, black=round(100 - white_pct, 1)),
        )


class GameOver(ToolOutput):
    termination: str  # checkmate, stalemate, insufficient_material, seventyfive_moves, ...
    winner: SideToMove | None


def _game_over(board: chess.Board) -> GameOver | None:
    outcome = board.outcome()
    if outcome is None:
        return None
    winner = None if outcome.winner is None else ("white" if outcome.winner else "black")
    return GameOver(termination=outcome.termination.name.lower(), winner=winner)


def san_line(board: chess.Board, moves: Sequence[chess.Move]) -> list[str]:
    line, board = [], board.copy(stack=False)
    for move in moves[:MAX_PV_PLIES]:
        line.append(board.san(move))
        board.push(move)
    return line


# analyze_position


class AnalyzeInput(ToolInput):
    fen: FEN
    multipv: int = Field(
        default=3, ge=1, le=5, description="How many of the best moves to return, best first."
    )
    depth: int = Field(
        default=DEFAULT_DEPTH,
        ge=MIN_DEPTH,
        le=MAX_DEPTH,
        description="Search depth in plies. The default suits almost every question.",
    )


class Line(ToolOutput):
    rank: int
    move: str  # SAN
    uci: str
    eval: Evaluation
    pv: list[str]  # SAN, starting with ``move``


class AnalyzeOutput(ToolOutput):
    position: PositionRef
    depth: int | None  # depth reached; None when the game is over
    game_over: GameOver | None
    lines: list[Line]


@registry.tool(timeout_s=TOOL_TIMEOUT_S, cacheable=True)
async def analyze_position(args: AnalyzeInput, ctx: TurnContext) -> AnalyzeOutput:
    """Engine analysis of a position: the best moves, best first, each with an evaluation,
    win% for both sides and the main line in SAN. Evaluations are from White's point of view:
    '+1.20' favours White, '#-3' means Black mates in 3. If the game is already over,
    'game_over' says how and 'lines' is empty. Call this before saying which move is best or
    who stands better."""
    board = chess.Board(args.fen)
    position = PositionRef.from_board(board)
    if (game_over := _game_over(board)) is not None:
        return AnalyzeOutput(position=position, depth=None, game_over=game_over, lines=[])

    infos = await get_engine_pool().analyse(board, depth=args.depth, multipv=args.multipv)
    lines = []
    for rank, info in enumerate(infos, start=1):
        score, pv = main_line(info)
        lines.append(
            Line(
                rank=rank,
                move=board.san(pv[0]),
                uci=pv[0].uci(),
                eval=Evaluation.from_score(score),
                pv=san_line(board, pv),
            )
        )
    return AnalyzeOutput(
        position=position, depth=infos[0].get("depth"), game_over=None, lines=lines
    )


# evaluate_move


class EvaluateInput(ToolInput):
    fen: FEN
    move: MoveText


class AlternativeOut(ToolOutput):
    move: str  # SAN
    mover_win_pct: float
    line: list[str]  # SAN from the position before the move


class SacrificeOut(ToolOutput):
    points: int  # material given up, net (P1 N3 B3 R5 Q9)
    squares: list[str]  # where the opponent can take it, or took it
    accepted: bool  # in the engine's line, the opponent takes it


def alternative_out(judgement: Judgement) -> AlternativeOut | None:
    alternative = judgement.alternative
    if alternative is None:
        return None
    return AlternativeOut(
        move=judgement.board.san(alternative.move),
        mover_win_pct=alternative.mover_win_pct,
        line=san_line(judgement.board, alternative.pv),
    )


def sacrifice_out(sacrifice: Sacrifice | None) -> SacrificeOut | None:
    if sacrifice is None:
        return None
    return SacrificeOut(
        points=sacrifice.points,
        squares=[chess.square_name(sq) for sq in sacrifice.squares],
        accepted=sacrifice.accepted,
    )


def game_over_error(board: chess.Board) -> ToolInputError | None:
    if (game_over := _game_over(board)) is None:
        return None
    return ToolInputError(
        "game_over",
        f"the game is already over ({game_over.termination}); there is no move to judge",
        termination=game_over.termination,
    )


class EvaluateOutput(ToolOutput):
    position: PositionRef
    position_after: PositionRef
    move: str  # SAN
    uci: str
    mover: SideToMove
    classification: winpct.Classification
    is_best: bool
    only_move: bool  # the only legal move, or every other move is 10+ points of win% worse
    missed_mate: bool
    mover_win_pct_before: float  # with best play from ``position``
    mover_win_pct_after: float  # after the move, with best play from there
    win_pct_drop: float
    eval_before: Evaluation
    eval_after: Evaluation
    best_move: str  # SAN
    best_line: list[str]  # SAN from ``position``
    alternative: AlternativeOut | None  # the strongest move other than the one played
    sacrifice: SacrificeOut | None
    refutation: list[str] | None  # SAN from ``position_after``; only for bad moves
    depth: int | None


@registry.tool(timeout_s=TOOL_TIMEOUT_S, cacheable=True, version=2)
async def evaluate_move(args: EvaluateInput, ctx: TurnContext) -> EvaluateOutput:
    """Judge one move: how much it changed the mover's win% compared with the engine's best
    move, and a classification: best, good, inaccuracy, mistake, blunder (a drop of 5, 10 and
    15 points of win%), or brilliant: a sound sacrifice of at least 2 points (a minor piece for
    a pawn, or the exchange) that is best or nearly so, leaves the mover at least equal, and
    wasn't needed to stay completely winning (the strongest other move scores under 90%).
    Also returns the best move with its line; 'alternative', the strongest move other than the
    one played; 'only_move' when every other move is 10+ points worse; 'sacrifice', what the
    move gives up; and, for an inaccuracy or worse, the refutation: the opponent's best reply
    line. Fields starting with 'mover_' are from the point of view of the player who moved;
    evaluations are from White's. Accepts the move in SAN or UCI. To walk through why a good
    move works (a brilliant one especially), use deep_analysis."""
    board = chess.Board(args.fen)
    if (error := game_over_error(board)) is not None:
        raise error
    move = parse_move(board, args.move)
    judgement = await judge_move(get_engine_pool(), board, move, depth=EVALUATE_DEPTH)

    board_after = judgement.after
    refutation = None
    if judgement.classification in winpct.BAD_MOVES:
        refutation = san_line(board_after, judgement.played_pv[1:]) or None

    return EvaluateOutput(
        position=PositionRef.from_board(board),
        position_after=PositionRef.from_board(board_after),
        move=board.san(move),
        uci=move.uci(),
        mover=side_to_move(board),
        classification=judgement.classification,
        is_best=judgement.is_best,
        only_move=judgement.only_move,
        missed_mate=judgement.missed_mate,
        mover_win_pct_before=judgement.mover_win_pct_before,
        mover_win_pct_after=judgement.mover_win_pct_after,
        win_pct_drop=judgement.drop,
        eval_before=Evaluation.from_score(judgement.best_score),
        eval_after=Evaluation.from_score(judgement.played_score),
        best_move=board.san(judgement.best_pv[0]),
        best_line=san_line(board, judgement.best_pv),
        alternative=alternative_out(judgement),
        sacrifice=sacrifice_out(judgement.sacrifice),
        refutation=refutation,
        depth=judgement.depth,
    )
