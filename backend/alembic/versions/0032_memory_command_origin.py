"""Keep explicit memory commands in transcripts but out of automatic replay."""
import sqlalchemy as sa
from alembic import op

revision = "0032_memory_command_origin"
down_revision = "0031_memory_controls"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("conversation_messages", sa.Column("memory_command", sa.Boolean(), nullable=False,
                                                       server_default=sa.false()))


def downgrade():
    op.drop_column("conversation_messages", "memory_command")
