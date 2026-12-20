"""Record terminal timing and outcome codes for investigation monitoring.

Revision ID: 0018_investigation_metrics
Revises: 0017_analysis_artifacts
"""

import sqlalchemy as sa
from alembic import op

revision = "0018_investigation_metrics"
down_revision = "0017_analysis_artifacts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("investigation_runs", sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("investigation_runs", sa.Column("outcome_code", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("investigation_runs", "outcome_code")
    op.drop_column("investigation_runs", "finished_at")
