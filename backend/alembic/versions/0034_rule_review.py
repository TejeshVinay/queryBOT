"""Freeze review evidence and distinguish a revision request from rejection."""
import sqlalchemy as sa
from alembic import op

revision = "0034_rule_review"
down_revision = "0033_memory_revision"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("rule_contracts", sa.Column("evidence", sa.JSON(), nullable=True))
    op.drop_constraint(op.f("ck_rule_contracts_status"), "rule_contracts", type_="check")
    op.create_check_constraint("status", "rule_contracts",
                               "status IN ('draft', 'validated', 'approved', 'rejected', 'revision_requested')")


def downgrade():
    op.execute("UPDATE rule_contracts SET status = 'rejected' WHERE status = 'revision_requested'")
    op.drop_constraint(op.f("ck_rule_contracts_status"), "rule_contracts", type_="check")
    op.create_check_constraint("status", "rule_contracts", "status IN ('draft', 'validated', 'approved', 'rejected')")
    op.drop_column("rule_contracts", "evidence")
