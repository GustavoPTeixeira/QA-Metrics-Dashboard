"""recurring marks on issues: team label and duplicate links

Revision ID: f3a8c2e5b9d1
Revises: e6b1c4d8a2f3
Create Date: 2026-12-17 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f3a8c2e5b9d1'
down_revision: Union[str, Sequence[str], None] = 'e6b1c4d8a2f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('issues') as batch_op:
        batch_op.add_column(sa.Column('recurring_label', sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column('duplicate_links', sa.JSON(), nullable=True))
    # Os tickets já gravados não têm a label nem os links: o próximo sync de cada conexão
    # é completo e traz tudo
    op.execute(sa.text("UPDATE connections SET needs_full_sync = :yes").bindparams(yes=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('issues') as batch_op:
        batch_op.drop_column('duplicate_links')
        batch_op.drop_column('recurring_label')
