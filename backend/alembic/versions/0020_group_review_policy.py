"""Configure source-specific reviewer and approver assignments.

Revision ID: 0020_group_review_policy
Revises: 0019_indexed_catalog_edges
"""

import sqlalchemy as sa
from alembic import op

revision = "0020_group_review_policy"
down_revision = "0019_indexed_catalog_edges"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sources", sa.Column("group_review_policy", sa.JSON(none_as_null=True), nullable=True))
    op.add_column("rule_contracts", sa.Column("submission", sa.JSON(none_as_null=True), nullable=True))


def downgrade():
    op.drop_column("rule_contracts", "submission")
    op.drop_column("sources", "group_review_policy")
