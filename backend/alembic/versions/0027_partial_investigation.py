"""Distinguish committed partial analytical evidence from completed answers."""
from alembic import op

revision = "0027_partial_investigation"
down_revision = "0026_grouping_batch"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint(op.f("ck_investigation_runs_status"), "investigation_runs", type_="check")
    op.create_check_constraint(op.f("ck_investigation_runs_status"), "investigation_runs",
        "status IN ('running', 'complete', 'partial', 'failed', 'cancelled')")


def downgrade():
    op.execute("UPDATE investigation_runs SET status = 'complete' WHERE status = 'partial'")
    op.drop_constraint(op.f("ck_investigation_runs_status"), "investigation_runs", type_="check")
    op.create_check_constraint(op.f("ck_investigation_runs_status"), "investigation_runs",
        "status IN ('running', 'complete', 'failed', 'cancelled')")
