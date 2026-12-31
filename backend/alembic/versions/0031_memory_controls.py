"""Separate workspace-member and conversation memory controls."""
import sqlalchemy as sa
from alembic import op

revision = "0031_memory_controls"
down_revision = "0030_memory_ledger"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("conversations", "memberships"):
        op.add_column(table, sa.Column("memory_settings", sa.JSON(), nullable=False, server_default="{}"))


def downgrade():
    for table in ("conversations", "memberships"):
        op.drop_column(table, "memory_settings")
