"""Idempotent execution of explicitly selected ingestion batches."""
import sqlalchemy as sa
from alembic import op

revision = "0026_grouping_batch"
down_revision = "0025_agent_checkpoint"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("grouping_runs", sa.Column("batch_id", sa.Text(), nullable=True))
    op.create_unique_constraint("uq_grouping_run_contract_batch", "grouping_runs", ["contract_id", "batch_id"])


def downgrade():
    op.drop_constraint("uq_grouping_run_contract_batch", "grouping_runs", type_="unique")
    op.drop_column("grouping_runs", "batch_id")
