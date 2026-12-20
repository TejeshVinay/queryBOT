"""Track every saved result consumed by cross-source analysis.

Revision ID: 0024_analysis_input_lineage
Revises: 0023_report_dashboards
"""

import sqlalchemy as sa
from alembic import op

revision = "0024_analysis_input_lineage"
down_revision = "0023_report_dashboards"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("analysis_artifact_inputs",
        sa.Column("analysis_id", sa.Uuid(), sa.ForeignKey("analysis_artifacts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("artifact_id", sa.Uuid(), sa.ForeignKey("query_artifacts.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_analysis_artifact_inputs_evidence", "analysis_artifact_inputs", ["artifact_id"])


def downgrade():
    op.drop_table("analysis_artifact_inputs")
