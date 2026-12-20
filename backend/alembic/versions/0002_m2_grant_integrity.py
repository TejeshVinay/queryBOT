"""Enforce source grant subject and membership integrity.

Revision ID: 0002_m2_grant_integrity
Revises: 0001_m1_identity_source
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_m2_grant_integrity"
down_revision = "0001_m1_identity_source"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Reject corrupt subjects before modifying data, so a failed upgrade is actionable.
    invalid = op.get_bind().execute(sa.text("""
        SELECT count(*) FROM source_grants g
        WHERE (g.subject_kind = 'workspace' AND g.subject_id IS NOT NULL)
           OR (g.subject_kind = 'user' AND (g.subject_id IS NULL OR NOT EXISTS (
               SELECT 1 FROM memberships m
               WHERE m.workspace_id = g.workspace_id AND m.user_id = g.subject_id)))
    """)).scalar_one()
    if invalid:
        raise RuntimeError("Cannot migrate source grants: invalid subjects or missing memberships")

    op.execute("""
        DELETE FROM source_grants a WHERE a.subject_kind = 'workspace'
          AND a.id NOT IN (
              SELECT DISTINCT ON (source_id, grant_epoch) id FROM source_grants
              WHERE subject_kind = 'workspace'
              ORDER BY source_id, grant_epoch, created_at, id
          )
    """)
    op.create_check_constraint(
        op.f("ck_source_grants_subject_pair"), "source_grants",
        "(subject_kind = 'workspace' AND subject_id IS NULL) OR "
        "(subject_kind = 'user' AND subject_id IS NOT NULL)",
    )
    op.create_foreign_key(
        "fk_source_grants_membership", "source_grants", "memberships",
        ["workspace_id", "subject_id"], ["workspace_id", "user_id"], ondelete="CASCADE",
    )
    op.create_foreign_key("fk_source_grants_subject_id_users", "source_grants", "users",
                          ["subject_id"], ["id"], ondelete="CASCADE")
    op.create_index(
        "uq_source_grants_workspace_epoch", "source_grants", ["source_id", "grant_epoch"],
        unique=True, postgresql_where=sa.text("subject_kind = 'workspace'"),
    )


def downgrade() -> None:
    op.drop_index("uq_source_grants_workspace_epoch", table_name="source_grants")
    op.drop_constraint("fk_source_grants_subject_id_users", "source_grants", type_="foreignkey")
    op.drop_constraint("fk_source_grants_membership", "source_grants", type_="foreignkey")
    op.drop_constraint(op.f("ck_source_grants_subject_pair"), "source_grants", type_="check")
