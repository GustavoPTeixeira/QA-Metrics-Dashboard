"""add issue source context (provider, project, type, assignee, raw status, link, labels)

Revision ID: a1f3c9e2b7d4
Revises: 56e557bd7a6d
Create Date: 2026-11-08 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a1f3c9e2b7d4'
down_revision: Union[str, Sequence[str], None] = '56e557bd7a6d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('issues') as batch_op:
        batch_op.add_column(sa.Column('provider', sa.String(length=30), nullable=False, server_default='manual'))
        batch_op.add_column(sa.Column('project', sa.String(length=200), nullable=True))
        # Tickets existentes eram todos tratados como bug
        batch_op.add_column(sa.Column('issue_type', sa.String(length=20), nullable=False, server_default='Bug'))
        batch_op.add_column(sa.Column('assignee', sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column('raw_status', sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column('source_url', sa.String(length=1000), nullable=True))
        batch_op.add_column(sa.Column('labels', sa.JSON(), nullable=True))
        batch_op.create_index(batch_op.f('ix_issues_project'), ['project'], unique=False)
        batch_op.create_index(batch_op.f('ix_issues_issue_type'), ['issue_type'], unique=False)

    # Preenche o provider dos tickets antigos pela convenção de prefixo usada até aqui
    op.execute("UPDATE issues SET provider = 'github' WHERE external_key LIKE 'GH-%'")
    op.execute("UPDATE issues SET provider = 'azure-devops' WHERE external_key LIKE 'ADO-%'")
    op.execute("UPDATE issues SET provider = 'jira' WHERE provider = 'manual'")


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('issues') as batch_op:
        batch_op.drop_index(batch_op.f('ix_issues_issue_type'))
        batch_op.drop_index(batch_op.f('ix_issues_project'))
        batch_op.drop_column('labels')
        batch_op.drop_column('source_url')
        batch_op.drop_column('raw_status')
        batch_op.drop_column('assignee')
        batch_op.drop_column('issue_type')
        batch_op.drop_column('project')
        batch_op.drop_column('provider')
