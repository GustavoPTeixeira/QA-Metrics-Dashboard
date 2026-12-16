"""part of the system from epics: modules per connection

Revision ID: e6b1c4d8a2f3
Revises: d5a9b3c7e2f1
Create Date: 2026-12-16 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e6b1c4d8a2f3'
down_revision: Union[str, Sequence[str], None] = 'd5a9b3c7e2f1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('modules') as batch_op:
        batch_op.add_column(sa.Column('connection_id', sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column('source', sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column('external_key', sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column('source_url', sa.String(length=1000), nullable=True))
        batch_op.create_index(batch_op.f('ix_modules_connection_id'), ['connection_id'], unique=False)
        batch_op.create_foreign_key(
            'fk_modules_connection_id', 'connections', ['connection_id'], ['id'], ondelete='SET NULL'
        )
    # O épico passa a ser a parte do sistema padrão: o próximo sync de cada conexão é completo
    # e reclassifica todos os tickets
    op.execute(sa.text("UPDATE connections SET needs_full_sync = :yes").bindparams(yes=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('modules') as batch_op:
        batch_op.drop_constraint('fk_modules_connection_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_modules_connection_id'))
        batch_op.drop_column('source_url')
        batch_op.drop_column('external_key')
        batch_op.drop_column('source')
        batch_op.drop_column('connection_id')