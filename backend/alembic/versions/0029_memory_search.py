"""Index the canonical transcript for lexical memory retrieval."""
from alembic import op

revision = "0029_memory_search"
down_revision = "0028_historical_citations"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE INDEX ix_conversation_message_fts ON conversation_messages "
               "USING gin (to_tsvector('english'::regconfig, content))")


def downgrade():
    op.drop_index("ix_conversation_message_fts", table_name="conversation_messages")
