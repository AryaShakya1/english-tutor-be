"""the daily Clue Hunt

- hunt_runs: one player's go at one day's museum mystery.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-23 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '0017'
down_revision: Union[str, Sequence[str], None] = '0016'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'hunt_runs',
        sa.Column('player_id', sa.Uuid(), nullable=False),
        sa.Column('day', sa.Integer(), nullable=False),
        sa.Column('mystery', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('found', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('links', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('locked', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('hints', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('pointed', sa.Integer(), nullable=True),
        sa.Column('wrong_links', sa.Integer(), server_default='0', nullable=False),
        sa.Column('wrong_checks', sa.Integer(), server_default='0', nullable=False),
        sa.Column('score', sa.Integer(), server_default='0', nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['player_id'], ['players.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('player_id', 'day'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('hunt_runs')
