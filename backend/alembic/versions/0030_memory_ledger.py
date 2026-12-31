"""Private, revisioned memory with an optional transcript origin."""
from alembic import op

revision = "0030_memory_ledger"
down_revision = "0029_memory_search"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE memory_facts (
            id uuid PRIMARY KEY,
            workspace_id uuid NOT NULL,
            user_id uuid NOT NULL,
            bucket text NOT NULL,
            key text NOT NULL,
            value text NOT NULL,
            active boolean NOT NULL,
            source_message_id uuid REFERENCES conversation_messages(id) ON DELETE CASCADE,
            supersedes_id uuid REFERENCES memory_facts(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (workspace_id, user_id) REFERENCES memberships(workspace_id, user_id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE UNIQUE INDEX ix_memory_active_key ON memory_facts (workspace_id, user_id, bucket, key) WHERE active")
    op.execute("CREATE INDEX ix_memory_fact_origin ON memory_facts (source_message_id)")


def downgrade():
    op.drop_table("memory_facts")
