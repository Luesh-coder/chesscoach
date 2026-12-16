"""puzzles: the Lichess puzzle bank

Revision ID: 0001
Revises:
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "puzzles",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("fen", sa.Text(), nullable=False),
        sa.Column("moves", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("rating_deviation", sa.SmallInteger(), nullable=False),
        sa.Column("popularity", sa.SmallInteger(), nullable=False),
        sa.Column("nb_plays", sa.Integer(), nullable=False),
        sa.Column("themes", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("opening_tags", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
        sa.Column("game_url", sa.Text(), nullable=True),
        sa.Column("random_key", sa.Double(), server_default=sa.text("random()"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_puzzles")),
    )
    op.create_index("ix_puzzles_themes", "puzzles", ["themes"], postgresql_using="gin")
    op.create_index("ix_puzzles_rating", "puzzles", ["rating"])
    op.create_index("ix_puzzles_random_key", "puzzles", ["random_key"])


def downgrade() -> None:
    op.drop_table("puzzles")
