"""Index published business document excerpts under datasource grants.

Revision ID: 0022_business_documents
Revises: 0021_saved_reports
"""

import sqlalchemy as sa
from alembic import op

revision = "0022_business_documents"
down_revision = "0021_saved_reports"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("business_documents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("grant_epoch", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("provenance", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("published_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                                ondelete="CASCADE", name="fk_business_documents_source_workspace"),
        sa.CheckConstraint("status IN ('draft', 'published', 'retired')", name="status"),
    )
    op.create_index("ix_business_documents_source_epoch", "business_documents", ["source_id", "grant_epoch", "status"])
    op.create_table("business_document_parts",
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("business_documents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
    )
    op.create_index("ix_business_document_parts_search", "business_document_parts",
                    [sa.text("to_tsvector('english'::regconfig, search_text)")], postgresql_using="gin")


def downgrade():
    op.drop_table("business_document_parts")
    op.drop_table("business_documents")
