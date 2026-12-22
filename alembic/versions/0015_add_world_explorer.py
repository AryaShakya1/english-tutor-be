"""the world explorer, in place of the brain workout

- world_known: what each player knows about each country (its flag, capital, place).
- world_rounds: the round a player is playing.
- workout_runs and word_reviews are dropped with their rows: the brain workout is gone. Learned words are not touched.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-22 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '0015'
down_revision: Union[str, Sequence[str], None] = '0014'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'world_known',
        sa.Column('player_id', sa.Uuid(), nullable=False),
        sa.Column('code', sa.String(length=2), nullable=False),
        sa.Column('kind', sa.String(length=8), nullable=False),
        sa.ForeignKeyConstraint(['player_id'], ['players.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('player_id', 'code', 'kind'),
    )
    op.create_table(
        'world_rounds',
        sa.Column('player_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('mode', sa.String(length=8), nullable=False),
        sa.Column('region', sa.String(length=16), nullable=False),
        sa.Column('items', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('results', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(['player_id'], ['players.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('player_id'),
    )
    op.drop_table('word_reviews')
    op.drop_table('workout_runs')


def downgrade() -> None:
    """Downgrade schema. The workout's tables come back empty."""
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
    op.drop_table('world_rounds')
    op.drop_table('world_known')
