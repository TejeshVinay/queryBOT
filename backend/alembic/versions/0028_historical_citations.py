"""Store direct historical citations on assistant messages."""
import sqlalchemy as sa
from alembic import op

revision = "0028_historical_citations"
down_revision = "0027_partial_investigation"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("conversation_messages", sa.Column("historical_citations", sa.JSON(none_as_null=True)))


def downgrade():
    op.drop_column("conversation_messages", "historical_citations")
