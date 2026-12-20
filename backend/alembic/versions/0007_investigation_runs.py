"""Persist streaming investigation runs and replay events.

Revision ID: 0007_investigation_runs
Revises: 0006_source_column_policy
"""

import sqlalchemy as sa
from alembic import op

revision = "0007_investigation_runs"
down_revision = "0006_source_column_policy"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "investigation_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id", "workspace_id", "user_id"],
                                ["conversations.id", "conversations.workspace_id", "conversations.user_id"],
                                name="fk_investigation_runs_conversation_owner", ondelete="CASCADE"),
        sa.CheckConstraint("status IN ('running', 'complete', 'failed', 'cancelled')", name="status"),
    )
    op.create_index("ix_investigation_runs_workspace_status", "investigation_runs", ["workspace_id", "status"])
    op.create_table(
        "investigation_events",
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("investigation_runs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("sequence", sa.Integer(), primary_key=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("investigation_events")
    op.drop_table("investigation_runs")
