"""Versioned grouping contracts and immutable original results.

Revision ID: 0011_grouping_contracts
Revises: 0010_rule_imports
"""

import sqlalchemy as sa
from alembic import op

revision = "0011_grouping_contracts"
down_revision = "0010_rule_imports"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "rule_contracts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("grant_epoch", sa.Integer(), nullable=False),
        sa.Column("rule_key", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("specification", sa.JSON(), nullable=False),
        sa.Column("validation", sa.JSON()),
        sa.Column("approval", sa.JSON()),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["source_id", "workspace_id"], ["sources.id", "sources.workspace_id"],
                                name="fk_rule_contracts_source_workspace", ondelete="CASCADE"),
        sa.UniqueConstraint("source_id", "rule_key", "version"),
        sa.CheckConstraint("status IN ('draft', 'validated', 'approved', 'rejected')", name="status"),
    )
    op.create_table(
        "grouping_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("contract_id", sa.Uuid(), sa.ForeignKey("rule_contracts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("original", sa.JSON(), nullable=False),
        sa.Column("review", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('review', 'approved', 'rejected')", name="status"),
    )
    op.create_index("ix_grouping_runs_contract_id", "grouping_runs", ["contract_id"])


def downgrade():
    op.drop_table("grouping_runs")
    op.drop_table("rule_contracts")
