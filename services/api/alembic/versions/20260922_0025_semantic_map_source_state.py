"""add semantic map source generation state

Revision ID: 20260922_0025
Revises: 20260922_0024
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260922_0025"
down_revision: str | None = "20260922_0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "semantic_map_source_states",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("course_id", sa.String(length=36), nullable=False),
        sa.Column("generation", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("generation >= 1", name="ck_semantic_map_source_states_generation"),
        sa.ForeignKeyConstraint(
            ["course_id", "user_id"],
            ["courses.id", "courses.user_id"],
            name="fk_semantic_map_source_states_course_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "course_id"),
    )
    op.add_column(
        "semantic_map_versions",
        sa.Column(
            "source_fingerprint_version",
            sa.String(length=32),
            server_default="semantic-map-source-v1",
            nullable=False,
        ),
    )
    op.add_column(
        "semantic_map_versions",
        sa.Column("source_generation", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_check_constraint(
        "ck_semantic_map_versions_source_generation",
        "semantic_map_versions",
        "source_generation >= 0",
    )
    op.create_check_constraint(
        "ck_semantic_map_versions_fingerprint_version",
        "semantic_map_versions",
        "length(btrim(source_fingerprint_version)) > 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_semantic_map_versions_fingerprint_version",
        "semantic_map_versions",
        type_="check",
    )
    op.drop_constraint(
        "ck_semantic_map_versions_source_generation",
        "semantic_map_versions",
        type_="check",
    )
    op.drop_column("semantic_map_versions", "source_generation")
    op.drop_column("semantic_map_versions", "source_fingerprint_version")
    op.drop_table("semantic_map_source_states")
