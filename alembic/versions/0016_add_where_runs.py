"""the daily "Where am I?"

- where_runs: one player's go at one day's five countries, with the points for each.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-22 21:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '0016'
down_revision: Union[str, Sequence[str], None] = '0015'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'where_runs',
        sa.Column('player_id', sa.Uuid(), nullable=False),
        sa.Column('day', sa.Integer(), nullable=False),
        sa.Column('codes', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('points', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('misses', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('shown', sa.Integer(), server_default='1', nullable=False),
        sa.Column('score', sa.Integer(), server_default='0', nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['player_id'], ['players.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('player_id', 'day'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('where_runs')
