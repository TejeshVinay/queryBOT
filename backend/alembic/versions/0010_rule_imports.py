"""Persist private grouping workbook import history.

Revision ID: 0010_rule_imports
Revises: 0009_semantic_entries
"""

import sqlalchemy as sa
from alembic import op

revision = "0010_rule_imports"
down_revision = "0009_semantic_entries"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "rule_imports",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("rows", sa.JSON(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id", "user_id"], ["memberships.workspace_id", "memberships.user_id"],
                                name="fk_rule_imports_membership", ondelete="CASCADE"),
        sa.UniqueConstraint("workspace_id", "user_id", "sha256"),
    )


def downgrade():
    op.drop_table("rule_imports")
