"""Allow SQLite source registrations.

Revision ID: 0003_sqlite_source_kind
Revises: 0002_m2_grant_integrity
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_sqlite_source_kind"
down_revision = "0002_m2_grant_integrity"
branch_labels = None
depends_on = None


def upgrade():
    # M1's explicit name was expanded by the metadata naming convention.
    op.drop_constraint(op.f("ck_sources_ck_sources_kind"), "sources", type_="check")
    op.create_check_constraint(op.f("ck_sources_kind"), "sources", "kind IN ('oracle', 'duckdb', 'sqlite')")


def downgrade():
    if op.get_bind().execute(sa.text("SELECT count(*) FROM sources WHERE kind = 'sqlite'")).scalar_one():
        raise RuntimeError("Cannot downgrade while SQLite sources exist")
    op.drop_constraint(op.f("ck_sources_kind"), "sources", type_="check")
    op.create_check_constraint(op.f("ck_sources_ck_sources_kind"), "sources", "kind IN ('oracle', 'duckdb')")
