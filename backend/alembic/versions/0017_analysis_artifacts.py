"""Persist isolated analysis outputs with immutable input lineage.

Revision ID: 0017_analysis_artifacts
Revises: 0016_managed_datasets
"""

import sqlalchemy as sa
from alembic import op

revision = "0017_analysis_artifacts"
down_revision = "0016_managed_datasets"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("analysis_artifacts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("input_artifact_id", sa.Uuid(), sa.ForeignKey("query_artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("runtime_image", sa.Text(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("output_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_analysis_artifacts_input", "analysis_artifacts", ["input_artifact_id"])


def downgrade():
    op.drop_table("analysis_artifacts")
