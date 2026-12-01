"""add users.picture: the https link of a Google profile picture

Nullable and without a default, so every existing user simply has no picture until their next Google sign-in.
Nothing is deleted.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-30 19:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0003'
down_revision: Union[str, Sequence[str], None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('users', sa.Column('picture', sa.String(length=2048), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'picture')
