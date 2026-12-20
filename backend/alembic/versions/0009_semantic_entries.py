"""Persist provenance and approval for source-scoped semantic entries.

Revision ID: 0009_semantic_entries
Revises: 0008_catalog_revisions
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0009_semantic_entries"
down_revision = "0008_catalog_revisions"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "semantic_entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("grant_epoch", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("definition", sa.Text(), nullable=False),
        sa.Column("target", sa.JSON(), nullable=False),
        sa.Column("synonyms", ARRAY(sa.Text()), nullable=False),
        sa.Column("provenance", sa.Text(), nullable=False),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("published_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                                name="fk_semantic_entries_source_workspace", ondelete="CASCADE"),
        sa.CheckConstraint("status IN ('draft', 'published')", name="status"),
    )
    op.create_index("ix_semantic_entries_source_epoch_status", "semantic_entries", ["source_id", "grant_epoch", "status"])


def downgrade():
    op.drop_table("semantic_entries")
