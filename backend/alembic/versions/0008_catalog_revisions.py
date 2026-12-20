"""Persist grant-scoped catalog revisions and independent search documents.

Revision ID: 0008_catalog_revisions
Revises: 0007_investigation_runs
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0008_catalog_revisions"
down_revision = "0007_investigation_runs"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "catalog_revisions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("grant_epoch", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.Text()),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                                name="fk_catalog_revisions_source_workspace", ondelete="CASCADE"),
    )
    op.create_index("ix_catalog_revisions_source_epoch", "catalog_revisions", ["source_id", "grant_epoch", "checked_at"])
    op.create_table(
        "catalog_objects",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("revision_id", sa.Uuid(), sa.ForeignKey("catalog_revisions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_catalog_objects_revision_id", "catalog_objects", ["revision_id"])
    op.create_table(
        "catalog_documents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("object_id", sa.Uuid(), sa.ForeignKey("catalog_objects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("identifier", sa.Text(), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
        sa.Column("trigrams", ARRAY(sa.Text()), nullable=False),
        sa.Column("embedding", ARRAY(sa.Float())),
        sa.CheckConstraint("kind IN ('table', 'column')", name="kind"),
    )
    op.create_index("ix_catalog_documents_object_id", "catalog_documents", ["object_id"])
    op.create_index("ix_catalog_documents_kind_identifier", "catalog_documents", ["kind", "identifier"])
    op.create_index("ix_catalog_documents_search", "catalog_documents",
                    [sa.text("to_tsvector('simple'::regconfig, search_text)")], postgresql_using="gin")
    op.create_index("ix_catalog_documents_trigrams", "catalog_documents", ["trigrams"], postgresql_using="gin")


def downgrade():
    op.drop_table("catalog_documents")
    op.drop_table("catalog_objects")
    op.drop_table("catalog_revisions")
