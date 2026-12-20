"""Add private, durable conversations.

Revision ID: 0004_conversations
Revises: 0003_sqlite_source_kind
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_conversations"
down_revision = "0003_sqlite_source_kind"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("id", "workspace_id", "user_id"),
        sa.ForeignKeyConstraint(["workspace_id", "user_id"], ["memberships.workspace_id", "memberships.user_id"],
                                name="fk_conversations_membership", ondelete="CASCADE"))
    op.create_index("ix_conversations_workspace_user", "conversations", ["workspace_id", "user_id"])
    op.create_table("conversation_messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("conversation_id", "sequence"),
        sa.CheckConstraint("sequence >= 0", name="sequence"),
        sa.CheckConstraint("role IN ('user', 'assistant', 'tool')", name="role"))


def downgrade():
    op.drop_table("conversation_messages")
    op.drop_index("ix_conversations_workspace_user", table_name="conversations")
    op.drop_table("conversations")
