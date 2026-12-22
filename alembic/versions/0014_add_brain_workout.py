"""a daily brain workout per player

- workout_runs: one row per player per Nepal day: the questions with their answers, a result for each answered one, the
  longest memory pattern repeated, and when it was finished.
- word_reviews: when a learned word comes back (spaced repetition). A learned word without a row is due the day after it
  was learned, so nothing has to be filled in here.

Nothing existing is changed or deleted.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-22 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '0014'
down_revision: Union[str, Sequence[str], None] = '0013'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'workout_runs',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('player_id', sa.Uuid(), nullable=False),
        sa.Column('day', sa.Integer(), nullable=False),
        sa.Column('items', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('results', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('best_tiles', sa.Integer(), server_default='0', nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['player_id'], ['players.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('player_id', 'day', name='uq_workout_runs_player_day'),
    )
    op.create_table(
        'word_reviews',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('player_id', sa.Uuid(), nullable=False),
        sa.Column('word', sa.String(length=5), nullable=False),
        sa.Column('strength', sa.Integer(), server_default='0', nullable=False),
        sa.Column('due_day', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['player_id'], ['players.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('player_id', 'word', name='uq_word_reviews_player_word'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('word_reviews')
    op.drop_table('workout_runs')
