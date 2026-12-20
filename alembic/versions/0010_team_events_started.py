"""the activity feed's "started" line

- team_events.kind may also be 'started': someone began today's word or crossword. The line is removed when that game is
  finished, so the feed never shows both.

Nothing existing is changed or deleted. Downgrade removes the 'started' rows first, then the old rule returns.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-20 19:30:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '0010'
down_revision: Union[str, Sequence[str], None] = '0009'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint('ck_team_events_kind', 'team_events', type_='check')
    op.create_check_constraint('ck_team_events_kind', 'team_events', "kind IN ('word', 'crossword', 'joined', 'streak', 'started')")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DELETE FROM team_events WHERE kind = 'started'")
    op.drop_constraint('ck_team_events_kind', 'team_events', type_='check')
    op.create_check_constraint('ck_team_events_kind', 'team_events', "kind IN ('word', 'crossword', 'joined', 'streak')")
