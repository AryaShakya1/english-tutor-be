"""the Clue Hunt becomes a trail

- hunt_runs.wrong_searches: how often the player looked in the wrong place.
- Unfinished runs from before the trail are removed: their clues have no riddles, so they cannot be played on. The hunt
  had not been released yet.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-23 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0018'
down_revision: Union[str, Sequence[str], None] = '0017'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('hunt_runs', sa.Column('wrong_searches', sa.Integer(), server_default='0', nullable=False))
    op.execute("DELETE FROM hunt_runs WHERE finished_at IS NULL AND mystery #> '{clues,0,riddle}' IS NULL")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('hunt_runs', 'wrong_searches')
