"""the Clue Hunt moves to Nepal and is only a hunt

- The steps after the trail (joining clues, placing everyone) are gone, and their columns with them.
- Unfinished runs of the old kind are removed: their halls and suspects no longer exist, so they cannot be played on.
  Finished ones keep their score. The hunt had not been released yet.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-23 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '0019'
down_revision: Union[str, Sequence[str], None] = '0018'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("DELETE FROM hunt_runs WHERE NOT mystery ? 'who' AND finished_at IS NULL")
    for column in ("links", "locked", "wrong_links", "wrong_checks"):
        op.drop_column("hunt_runs", column)


def downgrade() -> None:
    """Downgrade schema."""
    for column in ("links", "locked"):
        op.add_column("hunt_runs", sa.Column(column, postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False))
        op.alter_column("hunt_runs", column, server_default=None)
    for column in ("wrong_links", "wrong_checks"):
        op.add_column("hunt_runs", sa.Column(column, sa.Integer(), server_default="0", nullable=False))
