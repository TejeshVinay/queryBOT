"""M1 — identity and sources.

Creates workspaces, users, memberships, sources and source_grants. The composite foreign key
``fk_source_grants_source_workspace`` is the database-level guarantee that a grant cannot
point at a source from another workspace.

Revision ID: 0001_m1_identity_source
Revises:
Create Date: 2026-12-12
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_m1_identity_source"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_workspaces"),
    )

    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("issuer", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("issuer", "subject", name="uq_users_issuer_subject"),
    )

    op.create_table(
        "memberships",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "role IN ('owner', 'member', 'viewer', 'data_owner')", name="ck_memberships_role"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_memberships_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_memberships_user_id_users", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_memberships"),
        sa.UniqueConstraint(
            "workspace_id", "user_id", name="uq_memberships_workspace_id_user_id"
        ),
    )
    op.create_index("ix_memberships_user_id", "memberships", ["user_id"], unique=False)

    op.create_table(
        "sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("grant_epoch", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("connection_ref", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint("grant_epoch >= 1", name="ck_sources_grant_epoch"),
        sa.CheckConstraint("kind IN ('oracle', 'duckdb')", name="ck_sources_kind"),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name="fk_sources_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_sources_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sources"),
        sa.UniqueConstraint("id", "workspace_id", name="uq_sources_id_workspace_id"),
        sa.UniqueConstraint("workspace_id", "alias", name="uq_sources_workspace_id_alias"),
    )
    op.create_index("ix_sources_workspace_id", "sources", ["workspace_id"], unique=False)

    op.create_table(
        "source_grants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("subject_kind", sa.Text(), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=True),
        sa.Column("grant_epoch", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint("grant_epoch >= 1", name="ck_source_grants_grant_epoch"),
        sa.CheckConstraint(
            "subject_kind IN ('user', 'workspace')", name="ck_source_grants_subject_kind"
        ),
        sa.ForeignKeyConstraint(
            ["source_id", "workspace_id"],
            ["sources.id", "sources.workspace_id"],
            name="fk_source_grants_source_workspace",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_source_grants"),
        sa.UniqueConstraint(
            "source_id",
            "subject_kind",
            "subject_id",
            "grant_epoch",
            name="uq_source_grants_source_id_subject_kind_subject_id_grant_epoch",
        ),
    )
    op.create_index("ix_source_grants_source_id", "source_grants", ["source_id"], unique=False)
    op.create_index(
        "ix_source_grants_workspace_id", "source_grants", ["workspace_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_source_grants_workspace_id", table_name="source_grants")
    op.drop_index("ix_source_grants_source_id", table_name="source_grants")
    op.drop_table("source_grants")
    op.drop_index("ix_sources_workspace_id", table_name="sources")
    op.drop_table("sources")
    op.drop_index("ix_memberships_user_id", table_name="memberships")
    op.drop_table("memberships")
    op.drop_table("users")
    op.drop_table("workspaces")
