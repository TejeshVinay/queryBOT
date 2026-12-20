"""Track grant epochs used by saved investigation answers.

Revision ID: 0012_investigation_provenance
Revises: 0011_grouping_contracts
"""

import sqlalchemy as sa
from alembic import op

revision = "0012_investigation_provenance"
down_revision = "0011_grouping_contracts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("conversation_messages", sa.Column("source_access", sa.JSON(none_as_null=True)))
    op.add_column("investigation_runs", sa.Column("source_access", sa.JSON(none_as_null=True)))


def downgrade():
    op.drop_column("investigation_runs", "source_access")
    op.drop_column("conversation_messages", "source_access")
