"""Remember personal analytical notes within current source grants.

Revision ID: 0014_personal_memories
Revises: 0013_operational_limits
"""

import sqlalchemy as sa
from alembic import op

revision = "0014_personal_memories"
down_revision = "0013_operational_limits"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "personal_memories",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("grant_epoch", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("artifact_id", sa.Uuid(), sa.ForeignKey("query_artifacts.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["workspace_id", "user_id"], ["memberships.workspace_id", "memberships.user_id"],
                                name="fk_personal_memories_membership", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                                name="fk_personal_memories_source_workspace", ondelete="CASCADE"),
    )
    op.create_index("ix_personal_memories_owner_source", "personal_memories",
                    ["workspace_id", "user_id", "source_id", "grant_epoch"])


def downgrade():
    op.drop_table("personal_memories")
