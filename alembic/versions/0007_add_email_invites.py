"""email invites share the invite table

- team_invites.kind: 'code' (the 3-minute join code) or 'email' (a link sent to one address, 3 days). Every existing row is a code.
- team_invites.email: the address an email invite was sent to, lower-cased. Null for codes.
- uq_team_invites_live_email: one live (unused, unrevoked) email invite per team and address. An invite that is expired but
  never used or revoked still counts as live here, so the service revokes it before inserting a new one.

Nothing existing is changed or deleted.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-10 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('team_invites', sa.Column('kind', sa.String(length=10), server_default='code', nullable=False))
    op.add_column('team_invites', sa.Column('email', sa.String(length=320), nullable=True))
    op.create_index(
        'uq_team_invites_live_email',
        'team_invites',
        ['team_id', 'email'],
        unique=True,
        postgresql_where=sa.text("kind = 'email' AND used_at IS NULL AND revoked_at IS NULL"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('uq_team_invites_live_email', table_name='team_invites')
    # Email invites cannot exist without the columns, and the code-only table has no use for them.
    op.execute("DELETE FROM team_invites WHERE kind = 'email'")
    op.drop_column('team_invites', 'email')
    op.drop_column('team_invites', 'kind')
