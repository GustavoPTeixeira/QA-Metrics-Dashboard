"""add saved connections and link issues to the connection that imported them

Revision ID: b7e4d2a9c1f0
Revises: a1f3c9e2b7d4
Create Date: 2026-12-14 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b7e4d2a9c1f0'
down_revision: Union[str, Sequence[str], None] = 'a1f3c9e2b7d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'connections',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('provider', sa.String(length=30), nullable=False),
        sa.Column('config_encrypted', sa.Text(), nullable=False),
        sa.Column('mapping', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_sync_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_sync_status', sa.String(length=20), nullable=True),
        sa.Column('last_sync_message', sa.String(length=500), nullable=True),
        sa.Column('last_sync_total', sa.Integer(), nullable=True),
        sa.Column('last_sync_created', sa.Integer(), nullable=True),
        sa.Column('last_sync_updated', sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('issues') as batch_op:
        batch_op.add_column(sa.Column('connection_id', sa.String(length=36), nullable=True))
        batch_op.create_index(batch_op.f('ix_issues_connection_id'), ['connection_id'], unique=False)
        batch_op.create_foreign_key(
            'fk_issues_connection_id', 'connections', ['connection_id'], ['id'], ondelete='SET NULL'
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('issues') as batch_op:
        batch_op.drop_constraint('fk_issues_connection_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_issues_connection_id'))
        batch_op.drop_column('connection_id')
    op.drop_table('connections')
