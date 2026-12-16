"""scheduled incremental sync and tickets removed at the source

Revision ID: d5a9b3c7e2f1
Revises: c4f8e1a2d3b5
Create Date: 2026-12-14 22:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd5a9b3c7e2f1'
down_revision: Union[str, Sequence[str], None] = 'c4f8e1a2d3b5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('connections') as batch_op:
        batch_op.add_column(sa.Column('last_sync_kind', sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column('last_sync_removed', sa.Integer(), nullable=True))
        # Conexões existentes ganham o padrão combinado: sync automático a cada 30 min
        batch_op.add_column(sa.Column('sync_interval_minutes', sa.Integer(), nullable=False, server_default='30'))
        batch_op.add_column(sa.Column('sync_cursor_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('last_full_sync_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('needs_full_sync', sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table('issues') as batch_op:
        batch_op.add_column(sa.Column('removed_at_source_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('issues') as batch_op:
        batch_op.drop_column('removed_at_source_at')
    with op.batch_alter_table('connections') as batch_op:
        batch_op.drop_column('needs_full_sync')
        batch_op.drop_column('last_full_sync_at')
        batch_op.drop_column('sync_cursor_at')
        batch_op.drop_column('sync_interval_minutes')
        batch_op.drop_column('last_sync_removed')
        batch_op.drop_column('last_sync_kind')
