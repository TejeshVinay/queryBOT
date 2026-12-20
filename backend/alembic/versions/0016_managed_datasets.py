"""Record ownership and file lineage for isolated table imports.

Revision ID: 0016_managed_datasets
Revises: 0015_recoverable_investigations
"""

import sqlalchemy as sa
from alembic import op

revision = "0016_managed_datasets"
down_revision = "0015_recoverable_investigations"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("managed_datasets",
        sa.Column("source_id", sa.Uuid(), sa.ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("input_format", sa.Text(), nullable=False),
        sa.Column("sheet", sa.Text(), nullable=True),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("input_format IN ('csv', 'xlsx')", name="ck_managed_datasets_input_format"),
        sa.CheckConstraint("row_count >= 1", name="ck_managed_datasets_row_count"),
    )


def downgrade():
    op.drop_table("managed_datasets")
