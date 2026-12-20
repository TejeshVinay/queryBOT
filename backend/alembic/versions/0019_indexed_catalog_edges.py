"""Index both directions of each declared catalog relationship.

Revision ID: 0019_indexed_catalog_edges
Revises: 0018_investigation_metrics
"""

import sqlalchemy as sa
from alembic import op

revision = "0019_indexed_catalog_edges"
down_revision = "0018_investigation_metrics"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint("uq_catalog_objects_revision_object", "catalog_objects", ["revision_id", "id"])
    op.create_table("catalog_edges",
        sa.Column("revision_id", sa.Uuid(), primary_key=True),
        sa.Column("left_id", sa.Uuid(), primary_key=True),
        sa.Column("right_id", sa.Uuid(), primary_key=True),
        sa.ForeignKeyConstraint(["revision_id", "left_id"], ["catalog_objects.revision_id", "catalog_objects.id"],
                                ondelete="CASCADE", name="fk_catalog_edges_left"),
        sa.ForeignKeyConstraint(["revision_id", "right_id"], ["catalog_objects.revision_id", "catalog_objects.id"],
                                ondelete="CASCADE", name="fk_catalog_edges_right"),
    )
    op.create_index("ix_catalog_edges_target", "catalog_edges", ["revision_id", "right_id"])
    op.execute("""
        INSERT INTO catalog_edges (revision_id, left_id, right_id)
        SELECT origin.revision_id, least(origin.id, target.id), greatest(origin.id, target.id)
        FROM catalog_objects origin
        CROSS JOIN LATERAL json_array_elements(origin.payload->'foreign_keys') AS key(payload)
        JOIN catalog_objects target ON target.revision_id = origin.revision_id
          AND (target.payload->>'schema') IS NOT DISTINCT FROM coalesce(key.payload->>'target_schema', origin.payload->>'schema')
          AND lower(target.payload->>'name') = lower(key.payload->>'target_object')
        WHERE origin.id <> target.id
        ON CONFLICT DO NOTHING
    """)


def downgrade():
    op.drop_table("catalog_edges")
    op.drop_constraint("uq_catalog_objects_revision_object", "catalog_objects", type_="unique")
