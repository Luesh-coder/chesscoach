"""ORM models. Every model is imported here, so ``Base.metadata`` is complete for Alembic."""

from app.models.coach import CoachMessage, CoachSession
from app.models.game import Game, GameMove
from app.models.llm import Explanation, LlmUsage
from app.models.puzzle import Puzzle
from app.models.user import LearnerProfile, User

__all__ = [
    "CoachMessage",
    "CoachSession",
    "Explanation",
    "Game",
    "GameMove",
    "LearnerProfile",
    "LlmUsage",
    "Puzzle",
    "User",
]
