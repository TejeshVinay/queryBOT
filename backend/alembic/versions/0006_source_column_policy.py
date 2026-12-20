"""Persist source object policy.

Revision ID: 0006_source_column_policy
Revises: 0005_query_artifacts
"""

import sqlalchemy as sa
from alembic import op

revision = "0006_source_column_policy"
down_revision = "0005_query_artifacts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sources", sa.Column("column_policy", sa.JSON(none_as_null=True), nullable=True))


def downgrade():
    # Dropping a configured policy would silently restore full fixture access.
    if op.get_bind().execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM sources WHERE column_policy IS NOT NULL)"
    )).scalar_one():
        raise RuntimeError("Cannot downgrade while source column policies are configured")
    op.drop_column("sources", "column_policy")
