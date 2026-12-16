"""The ``find_puzzles`` tool: rated puzzles from the Lichess bank."""

from __future__ import annotations

import logging

from pydantic import Field, model_validator

from app.db import get_sessionmaker
from app.puzzles.bank import puzzle_start, sample_puzzles
from app.puzzles.themes import PuzzleTheme
from app.tools.context import TurnContext
from app.tools.registry import registry
from app.tools.schemas import PositionRef, ToolInput, ToolOutput

logger = logging.getLogger(__name__)


class FindPuzzlesInput(ToolInput):
    themes: list[PuzzleTheme] = Field(
        min_length=1,
        max_length=3,
        description=(
            "Lichess puzzle themes; every puzzle returned has all of them. "
            "E.g. ['fork'], ['mateIn2', 'backRankMate'], ['pin', 'endgame']."
        ),
    )
    rating_min: int = Field(ge=400, le=3300, description="Lowest puzzle rating (Lichess scale).")
    rating_max: int = Field(ge=400, le=3300, description="Highest puzzle rating.")
    n: int = Field(default=3, ge=1, le=10, description="How many puzzles.")
    exclude_ids: list[str] = Field(
        default_factory=list,
        max_length=100,
        description="Puzzle ids to skip, such as ones already used in this session.",
    )

    @model_validator(mode="after")
    def _rating_range(self) -> FindPuzzlesInput:
        if self.rating_min > self.rating_max:
            raise ValueError("rating_min must not be above rating_max")
        return self


class FoundPuzzle(ToolOutput):
    id: str
    rating: int
    themes: list[str]
    position: PositionRef  # what the solver sees, the solver to move
    last_move: str  # the opponent's move that set up the puzzle (SAN, played before `position`)
    solution: list[str]  # SAN from `position`: the solver's moves and the forced replies
    game_url: str | None  # the Lichess game the puzzle comes from


class FindPuzzlesOutput(ToolOutput):
    puzzles: list[FoundPuzzle]


@registry.tool(timeout_s=3)
async def find_puzzles(args: FindPuzzlesInput, ctx: TurnContext) -> FindPuzzlesOutput:
    """Random rated puzzles from the Lichess puzzle bank (real games, solutions verified by
    engine) that have all the given themes and a rating in range. Each puzzle comes with the
    position the solver sees, the opponent's move that set it up, and the full solution: every
    move of the solver's in it is the only one that works. Fewer than n come back if few puzzles
    match; try a wider rating range or fewer themes. Don't reveal the solution unless the user
    gives up or asks."""
    async with get_sessionmaker()() as session:
        puzzles = await sample_puzzles(
            session,
            themes=args.themes,
            rating_min=args.rating_min,
            rating_max=args.rating_max,
            n=args.n,
            exclude_ids=args.exclude_ids,
        )
    found = []
    for puzzle in puzzles:
        try:
            start = puzzle_start(puzzle)
        except ValueError:
            logger.warning("skipping puzzle %s: its moves don't fit its FEN", puzzle.id)
            continue
        found.append(
            FoundPuzzle(
                id=puzzle.id,
                rating=puzzle.rating,
                themes=list(puzzle.themes),
                position=PositionRef.from_board(start.board),
                last_move=start.last_move_san,
                solution=start.solution_san,
                game_url=puzzle.game_url,
            )
        )
    return FindPuzzlesOutput(puzzles=found)
