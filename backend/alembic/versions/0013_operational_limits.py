"""Index investigation admission and expired result cleanup.

Revision ID: 0013_operational_limits
Revises: 0012_investigation_provenance
"""

import sqlalchemy as sa
from alembic import op

revision = "0013_operational_limits"
down_revision = "0012_investigation_provenance"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("investigation_runs", sa.Column("started_at", sa.DateTime(timezone=True)))
    op.execute("UPDATE investigation_runs SET started_at = least(now(), deadline - interval '60 seconds')")
    op.alter_column("investigation_runs", "started_at", nullable=False, server_default=sa.func.now())
    op.create_index("ix_investigation_runs_workspace_started_at", "investigation_runs", ["workspace_id", "started_at"])
    op.create_index("ix_query_artifacts_created_at", "query_artifacts", ["created_at"])


def downgrade():
    op.drop_index("ix_query_artifacts_created_at", table_name="query_artifacts")
    op.drop_index("ix_investigation_runs_workspace_started_at", table_name="investigation_runs")
    op.drop_column("investigation_runs", "started_at")
