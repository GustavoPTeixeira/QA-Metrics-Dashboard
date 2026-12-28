"""epics are their own ticket type and don't count as tickets (D10)

Revision ID: b2d6f0a4c8e3
Revises: f3a8c2e5b9d1
Create Date: 2026-12-24 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b2d6f0a4c8e3'
down_revision: Union[str, Sequence[str], None] = 'f3a8c2e5b9d1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Os épicos já gravados estão como "Story": o próximo sync de cada conexão é completo
    # e grava o tipo "Epic", que sai das contas da tela inicial
    op.execute(sa.text("UPDATE connections SET needs_full_sync = :yes").bindparams(yes=True))


def downgrade() -> None:
    """Downgrade schema."""
    # Nada a desfazer: o sync completo só relê os tickets
