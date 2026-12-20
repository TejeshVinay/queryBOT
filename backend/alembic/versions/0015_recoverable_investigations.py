"""Retain pending objectives for retry after an interrupted investigation.

Revision ID: 0015_recoverable_investigations
Revises: 0014_personal_memories
"""

import sqlalchemy as sa
from alembic import op

revision = "0015_recoverable_investigations"
down_revision = "0014_personal_memories"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("investigation_runs", sa.Column("request_payload", sa.JSON(none_as_null=True), nullable=True))
    op.create_index("ix_investigation_runs_conversation_started", "investigation_runs", ["conversation_id", "started_at"])
    op.create_index("ix_investigation_runs_pending_retention", "investigation_runs", ["started_at"],
                    postgresql_where=sa.text("request_payload IS NOT NULL"))


def downgrade():
    op.drop_index("ix_investigation_runs_pending_retention", table_name="investigation_runs")
    op.drop_index("ix_investigation_runs_conversation_started", table_name="investigation_runs")
    op.drop_column("investigation_runs", "request_payload")
