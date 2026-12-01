"""when a word was learned, which Nepal day a game started on, and the streak's last played day

- learned_words.learned_at: backfilled from the player's finished game for that word (its start time), else the
  time this migration runs. Learned words only ever come from finished games, so the fallback is for stray rows.
- games.started_day: the Nepal day number (UTC+5:45) of created_at; new rows default to today's Nepal day.
- games.cluster_id: which cluster a game's word belongs to (null for games made before clusters existed).
- players.last_played_day replaces last_win_day (the streak now counts any finished word); the old value is copied,
  so every existing streak and best streak is kept as it was.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-01 16:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Whole days since 1970-01-01 on the Nepal calendar: (epoch seconds + 5h45m) / 86400, rounded down.
NEPAL_DAY_NOW = "floor((extract(epoch from now()) + 20700) / 86400)::int"
NEPAL_DAY_OF_CREATED_AT = "floor((extract(epoch from created_at) + 20700) / 86400)::int"


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('learned_words', sa.Column('learned_at', sa.DateTime(timezone=True), nullable=True))
    op.execute(
        """
        UPDATE learned_words lw SET learned_at = COALESCE(
            (SELECT min(g.created_at) FROM games g
             WHERE g.player_id = lw.player_id AND g.word = lw.word AND g.status IN ('won', 'lost')),
            now())
        """
    )
    op.alter_column('learned_words', 'learned_at', nullable=False, server_default=sa.text('now()'))

    op.add_column('games', sa.Column('started_day', sa.Integer(), nullable=True))
    op.execute(f"UPDATE games SET started_day = {NEPAL_DAY_OF_CREATED_AT}")
    op.alter_column('games', 'started_day', nullable=False, server_default=sa.text(NEPAL_DAY_NOW))
    op.add_column('games', sa.Column('cluster_id', sa.String(length=32), nullable=True))
    op.create_index('ix_games_player_started_day', 'games', ['player_id', 'started_day'])

    op.add_column('players', sa.Column('last_played_day', sa.Integer(), nullable=True))
    op.execute("UPDATE players SET last_played_day = last_win_day")
    op.drop_column('players', 'last_win_day')


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column('players', sa.Column('last_win_day', sa.Integer(), nullable=True))
    op.execute("UPDATE players SET last_win_day = last_played_day")
    op.drop_column('players', 'last_played_day')

    op.drop_index('ix_games_player_started_day', table_name='games')
    op.drop_column('games', 'cluster_id')
    op.drop_column('games', 'started_day')

    op.drop_column('learned_words', 'learned_at')
