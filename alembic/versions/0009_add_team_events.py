"""the team activity feed

- team_events: one row per thing a teammate did (finished the word or the crossword, joined, a team streak milestone),
  written once per team. Holds counts and results only. Rows go with their team or user.

Nothing existing is changed or deleted.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-20 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'team_events',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('team_id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('detail', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('ref', sa.String(length=64), server_default='', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("kind IN ('word', 'crossword', 'joined', 'streak')", name='ck_team_events_kind'),
        sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('team_id', 'kind', 'user_id', 'ref', name='uq_team_events_once'),
    )
    op.create_index('ix_team_events_team_created', 'team_events', ['team_id', sa.text('created_at DESC')], unique=False)
    op.create_index('uq_team_events_streak_once', 'team_events', ['team_id', 'ref'], unique=True, postgresql_where=sa.text("kind = 'streak'"))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('uq_team_events_streak_once', table_name='team_events', postgresql_where=sa.text("kind = 'streak'"))
    op.drop_index('ix_team_events_team_created', table_name='team_events')
    op.drop_table('team_events')
