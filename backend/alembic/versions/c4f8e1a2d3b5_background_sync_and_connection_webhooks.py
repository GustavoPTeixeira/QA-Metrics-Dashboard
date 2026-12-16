"""background sync state and per-connection webhooks

Revision ID: c4f8e1a2d3b5
Revises: b7e4d2a9c1f0
Create Date: 2026-12-14 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c4f8e1a2d3b5'
down_revision: Union[str, Sequence[str], None] = 'b7e4d2a9c1f0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('connections') as batch_op:
        batch_op.add_column(sa.Column('last_sync_with_history', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('sync_started_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('webhook_secret_encrypted', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('last_webhook_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('connections') as batch_op:
        batch_op.drop_column('last_webhook_at')
        batch_op.drop_column('webhook_secret_encrypted')
        batch_op.drop_column('sync_started_at')
        batch_op.drop_column('last_sync_with_history')
