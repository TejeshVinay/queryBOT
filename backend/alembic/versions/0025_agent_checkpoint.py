"""Durable private analytical checkpoints."""
import sqlalchemy as sa
from alembic import op

revision = "0025_agent_checkpoint"
down_revision = "0024_analysis_input_lineage"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("investigation_runs", sa.Column("checkpoint", sa.JSON(none_as_null=True)))
    op.add_column("query_artifacts", sa.Column("discovery", sa.JSON(none_as_null=True)))
    op.create_index("ix_query_artifacts_discovery", "query_artifacts", ["workspace_id", "user_id", "source_id", "created_at"], postgresql_where=sa.text("discovery IS NOT NULL"))


def downgrade():
    op.drop_index("ix_query_artifacts_discovery", table_name="query_artifacts")
    op.drop_column("query_artifacts", "discovery")
    op.drop_column("investigation_runs", "checkpoint")
