"""Reject stale writes from interrupted or overlapping conversation turns."""
import sqlalchemy as sa
from alembic import op

revision = "0033_memory_revision"
down_revision = "0032_memory_command_origin"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("memberships", sa.Column("memory_revision", sa.BigInteger(), nullable=False, server_default="0"))


def downgrade():
    op.drop_column("memberships", "memory_revision")
