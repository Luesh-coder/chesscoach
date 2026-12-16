"""The line behind a move: Stockfish's line after it, checked ply by ply.

An engine's principal variation is only as good as the one search that produced it. Here every
position along the line gets its own search (depth 18, as ``evaluate_move``), in parallel:

* **Continuity.** A move in the line is kept if it doesn't cost the side making it
  ``CONTINUITY`` points of win% (an inaccuracy by our own scale), or if it is its own
  position's best move (then a drop is drift between two searches, not a worse move).
  Stockfish often prefers a different move further down a line with the same value; that is
  fine. If a move does lose
  that much, the line is replaced from there by that position's own best line and checked
  again, at most ``MAX_SPLICES`` times; after that it is cut short (``truncated``).
* **Length.** The line runs to ``AFTER_PAYOFF`` plies after the payoff (see ``story``), mate,
  or ``MAX_LINE_PLIES``. A line that ends before its payoff is extended with the last
  position's own best line, at most ``MAX_EXTENSIONS`` times. Material is static, so the payoff
  is found before searching and positions past it are never searched.
* **Only moves.** On the mover's plies the search is multipv 2, so each of the mover's moves
  can be marked as the only good one.

Searches go through ``LimitedAnalyser``, which caps how many engines deep analyses use at once,
so other tool calls always find one free.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import chess
import chess.engine

from app.tools.deep.story import AFTER_PAYOFF, find_payoff
from app.tools.engine import winpct
from app.tools.engine.judge import JUDGE_DEPTH, ONLY_MOVE_GAP, Alternative, Judgement, main_line
from app.tools.engine.pool import Analyser

MAX_LINE_PLIES = 16  # including the move itself
CONTINUITY = winpct.INACCURACY
MAX_SPLICES = 2
MAX_EXTENSIONS = 2
DEFAULT_SEARCH_LIMIT = 3


# Sharing the engine pool


class LimitedAnalyser:
    """An ``Analyser`` that runs at most as many searches at once as its semaphore allows."""

    def __init__(self, inner: Analyser, limit: asyncio.Semaphore) -> None:
        self._inner = inner
        self._limit = limit

    async def analyse(
        self,
        board: chess.Board,
        *,
        depth: int,
        multipv: int = 1,
        root_moves: Iterable[chess.Move] | None = None,
    ) -> list[chess.engine.InfoDict]:
        async with self._limit:
            return await self._inner.analyse(
                board, depth=depth, multipv=multipv, root_moves=root_moves
            )


_limit_size = DEFAULT_SEARCH_LIMIT
# A semaphore belongs to the event loop it is first used in, so keep one per loop.
_limit: tuple[asyncio.AbstractEventLoop, asyncio.Semaphore] | None = None


def set_search_limit(searches: int | None) -> None:
    """How many searches all deep analyses together may run at once; None resets the default.
    ``app.tools.runtime`` sets one less than the pool size."""
    global _limit_size, _limit
    _limit_size = DEFAULT_SEARCH_LIMIT if searches is None else max(1, searches)
    _limit = None


def limited(pool: Analyser) -> LimitedAnalyser:
    """``pool``, sharing the deep-analysis search limit."""
    global _limit
    loop = asyncio.get_running_loop()
    if _limit is None or _limit[0] is not loop:
        _limit = (loop, asyncio.Semaphore(_limit_size))
    return LimitedAnalyser(pool, _limit[1])


# Searches


@dataclass(frozen=True)
class Search:
    """One search of a position: its best lines, best first."""

    lines: list[tuple[chess.engine.PovScore, list[chess.Move]]]
    depth: int | None

    @property
    def best_score(self) -> chess.engine.PovScore:
        return self.lines[0][0]

    @property
    def best_pv(self) -> list[chess.Move]:
        return self.lines[0][1]


async def search(
    analyser: Analyser, board: chess.Board, *, depth: int = JUDGE_DEPTH, multipv: int = 1
) -> Search:
    infos = await analyser.analyse(board, depth=depth, multipv=multipv)
    return Search(lines=[main_line(info) for info in infos], depth=infos[0].get("depth"))


def win_pct(color: chess.Color, board: chess.Board, found: Search | None) -> float:
    """``color``'s win% in ``board``: from the game's result if it is over, else the search."""
    outcome = board.outcome()
    if outcome is not None:
        if outcome.winner is None:
            return 50.0
        return 100.0 if outcome.winner == color else 0.0
    assert found is not None, "a position still in play needs a search"
    return round(winpct.win_pct(found.best_score.pov(color)), 1)


# The line


@dataclass(frozen=True)
class LinePly:
    ply: int  # 1 is the move being analysed
    board: chess.Board  # before the move
    move: chess.Move
    after: chess.Board
    score_after: chess.engine.PovScore | None  # best play after the move; None if it ends the game
    mover_win_pct: float  # the ply-1 player's win% after this move, with best play from there
    best_win_pct: float  # the ply-1 player's win% with best play from ``board``
    is_best: bool  # the engine's first choice in ``board``
    alternative: Alternative | None  # on the ply-1 player's moves: the strongest other move
    only_move: bool | None  # on the ply-1 player's moves


@dataclass(frozen=True)
class EvaluatedLine:
    plies: list[LinePly]
    spliced: int  # times a move was replaced for losing CONTINUITY or more
    extended: int  # times the line was extended because it ended before its payoff
    truncated: bool  # cut short at a move that kept losing CONTINUITY or more


def _boards(root: chess.Board, moves: Sequence[chess.Move]) -> list[chess.Board]:
    """``root`` and the position after each move, stopping when the game ends."""
    boards = [root.copy(stack=False)]
    for move in moves:
        if boards[-1].is_game_over():
            break
        after = boards[-1].copy(stack=False)
        after.push(move)
        boards.append(after)
    return boards


async def build_line(
    analyser: Analyser, judgement: Judgement, first: Search | None, *, depth: int = JUDGE_DEPTH
) -> EvaluatedLine:
    """The checked line from ``judgement``'s move. ``first`` is a search of the position after
    the move (the defender's options), whose best line is where the walk starts; None when the
    move ends the game."""
    root, mover = judgement.board, judgement.mover
    searches: dict[str, Search] = {}
    moves = [judgement.move]
    if first is not None:
        searches[judgement.after.fen()] = first
        moves += first.best_pv
    spliced = extended = 0
    truncated = False

    while True:
        moves = moves[:MAX_LINE_PLIES]
        boards = _boards(root, moves)
        moves = moves[: len(boards) - 1]
        payoff = find_payoff(root, moves)
        if payoff is not None:
            moves = moves[: payoff.ply + AFTER_PAYOFF]
            boards = boards[: len(moves) + 1]

        todo = {b.fen(): b for b in boards[1:] if not b.is_game_over() and b.fen() not in searches}
        found = await asyncio.gather(
            *(
                search(analyser, b, depth=depth, multipv=2 if b.turn == mover else 1)
                for b in todo.values()
            )
        )
        searches.update(zip(todo, found, strict=True))

        bad = _first_discontinuity(boards, moves, searches)
        if bad is not None:
            if spliced < MAX_SPLICES:
                moves = moves[: bad - 1] + searches[boards[bad - 1].fen()].best_pv
                spliced += 1
                continue
            moves, boards, truncated = moves[: bad - 1], boards[:bad], True
            break

        last = boards[-1]
        if (
            payoff is None
            and len(moves) < MAX_LINE_PLIES
            and not last.is_game_over()
            and extended < MAX_EXTENSIONS
        ):
            moves = moves + searches[last.fen()].best_pv
            extended += 1
            continue
        break

    plies = [_ply(i, boards, moves, judgement, searches) for i in range(1, len(moves) + 1)]
    return EvaluatedLine(plies=plies, spliced=spliced, extended=extended, truncated=truncated)


def _first_discontinuity(
    boards: list[chess.Board], moves: list[chess.Move], searches: dict[str, Search]
) -> int | None:
    """The first ply after ply 1 whose move costs its side CONTINUITY or more and isn't its
    position's best move."""
    for i in range(2, len(boards)):
        before, after = boards[i - 1], boards[i]
        if moves[i - 1] == searches[before.fen()].best_pv[0]:
            continue
        side = before.turn
        cost = win_pct(side, before, searches.get(before.fen())) - win_pct(
            side, after, searches.get(after.fen())
        )
        if cost >= CONTINUITY:
            return i
    return None


def _ply(
    i: int,
    boards: list[chess.Board],
    moves: list[chess.Move],
    judgement: Judgement,
    searches: dict[str, Search],
) -> LinePly:
    board, move, after = boards[i - 1], moves[i - 1], boards[i]
    mover = judgement.mover
    if i == 1:  # the move itself: the judgement's numbers, as evaluate_move reports them
        return LinePly(
            ply=1,
            board=board,
            move=move,
            after=after,
            score_after=None if after.is_game_over() else judgement.played_score,
            mover_win_pct=judgement.mover_win_pct_after,
            best_win_pct=judgement.mover_win_pct_before,
            is_best=judgement.is_best,
            alternative=judgement.alternative,
            only_move=judgement.only_move,
        )
    here = searches[board.fen()]
    best_win = win_pct(mover, board, here)
    is_best = move == here.best_pv[0]
    alternative = only_move = None
    if board.turn == mover:
        others = [(score, pv) for score, pv in here.lines if pv[0] != move]
        if others:
            score, pv = others[0]
            alternative = Alternative(score, pv, round(winpct.win_pct(score.pov(mover)), 1))
        only_move = alternative is None or (
            is_best and best_win - alternative.mover_win_pct >= ONLY_MOVE_GAP
        )
    found_after = searches.get(after.fen())
    return LinePly(
        ply=i,
        board=board,
        move=move,
        after=after,
        score_after=None if found_after is None else found_after.best_score,
        mover_win_pct=win_pct(mover, after, found_after),
        best_win_pct=best_win,
        is_best=is_best,
        alternative=alternative,
        only_move=only_move,
    )
