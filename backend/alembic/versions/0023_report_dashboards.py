"""Store private dashboards as ordered references to saved reports.

Revision ID: 0023_report_dashboards
Revises: 0022_business_documents
"""

import sqlalchemy as sa
from alembic import op

revision = "0023_report_dashboards"
down_revision = "0022_business_documents"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("report_dashboards",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("report_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["workspace_id", "user_id"], ["memberships.workspace_id", "memberships.user_id"],
                                ondelete="CASCADE", name="fk_report_dashboards_membership"),
    )
    op.create_index("ix_report_dashboards_owner", "report_dashboards", ["workspace_id", "user_id", "created_at"])


def downgrade():
    op.drop_table("report_dashboards")
