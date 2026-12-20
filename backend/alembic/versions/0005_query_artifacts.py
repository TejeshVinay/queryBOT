"""Store private, source-scoped query evidence.

Revision ID: 0005_query_artifacts
Revises: 0004_conversations
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_query_artifacts"
down_revision = "0004_conversations"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("query_artifacts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("grant_epoch", sa.Integer(), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("result_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id", "user_id"], ["memberships.workspace_id", "memberships.user_id"],
                                name="fk_query_artifacts_membership", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                                name="fk_query_artifacts_source_workspace", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["conversation_id", "workspace_id", "user_id"],
                                ["conversations.id", "conversations.workspace_id", "conversations.user_id"],
                                name="fk_query_artifacts_conversation_owner", ondelete="CASCADE"))
    op.create_index("ix_query_artifacts_owner", "query_artifacts", ["workspace_id", "user_id"])


def downgrade():
    op.drop_index("ix_query_artifacts_owner", table_name="query_artifacts")
    op.drop_table("query_artifacts")
