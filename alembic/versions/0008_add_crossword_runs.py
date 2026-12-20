"""a daily crossword per player

- crossword_runs: one row per player per Nepal day, holding the letters typed so far, the free reveals used and how the
  puzzle ended (in progress, solved or revealed). The puzzles themselves are a data file, not a table.

Nothing existing is changed or deleted.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-18 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0008'
down_revision: Union[str, Sequence[str], None] = '0007'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'crossword_runs',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('player_id', sa.Uuid(), nullable=False),
        sa.Column('day', sa.Integer(), nullable=False),
        sa.Column('letters', sa.String(length=25), nullable=False),
        sa.Column('hints_used', sa.Integer(), server_default='0', nullable=False),
        sa.Column('status', sa.String(length=16), server_default='in_progress', nullable=False),
        sa.Column('solved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("status IN ('in_progress', 'solved', 'revealed')", name='ck_crossword_runs_status'),
        sa.ForeignKeyConstraint(['player_id'], ['players.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('player_id', 'day', name='uq_crossword_runs_player_day'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('crossword_runs')
