"""the Clue Hunt has four clues instead of nine

Unfinished runs with the long trail are removed, so today's can be begun again as a short one. Finished ones keep their
score. The hunt had not been released yet.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-23 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '0020'
down_revision: Union[str, Sequence[str], None] = '0019'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("DELETE FROM hunt_runs WHERE finished_at IS NULL AND jsonb_array_length(mystery -> 'clues') > 4")


def downgrade() -> None:
    """Downgrade schema."""
