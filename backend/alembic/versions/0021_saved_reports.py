"""Save private analytical reports with revocable datasource lineage.

Revision ID: 0021_saved_reports
Revises: 0020_group_review_policy
"""

import sqlalchemy as sa
from alembic import op

revision = "0021_saved_reports"
down_revision = "0020_group_review_policy"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("saved_reports",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("grant_epoch", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("binds", sa.JSON(), nullable=False),
        sa.Column("latest_artifact_id", sa.Uuid(), sa.ForeignKey("query_artifacts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["workspace_id", "user_id"], ["memberships.workspace_id", "memberships.user_id"],
                                ondelete="CASCADE", name="fk_saved_reports_membership"),
        sa.ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                                ondelete="CASCADE", name="fk_saved_reports_source_workspace"),
    )
    op.create_index("ix_saved_reports_owner", "saved_reports", ["workspace_id", "user_id", "created_at"])


def downgrade():
    op.drop_table("saved_reports")
