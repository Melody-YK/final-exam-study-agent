"""Add versioned, principal-scoped semantic map projections.

Revision ID: 20260922_0024
Revises: 20260913_0023
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260922_0024"
down_revision: str | None = "20260913_0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_HASH_CHECK = "source_fingerprint ~ '^[0-9a-f]{64}$'"


def upgrade() -> None:
    op.create_table(
        "semantic_map_versions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("course_id", sa.String(length=36), nullable=False),
        sa.Column("embedding_model_id", sa.String(length=36), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("distance_function", sa.String(length=32), nullable=False),
        sa.Column("provider_alias", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=255), nullable=False),
        sa.Column("contract_version", sa.String(length=32), nullable=False),
        sa.Column("source_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("point_count", sa.Integer(), nullable=False),
        sa.Column("algorithm", sa.String(length=32), nullable=False),
        sa.Column("algorithm_version", sa.String(length=32), nullable=False),
        sa.Column("parameters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("random_seed", sa.Integer(), nullable=True),
        sa.Column("bounds", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failure_code", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("dimensions > 0", name="ck_semantic_map_versions_dimensions"),
        sa.CheckConstraint("point_count >= 0", name="ck_semantic_map_versions_point_count"),
        sa.CheckConstraint("attempt_count >= 0", name="ck_semantic_map_versions_attempt_count"),
        sa.CheckConstraint(_HASH_CHECK, name="ck_semantic_map_versions_source_fingerprint"),
        sa.CheckConstraint(
            "distance_function IN ('cosine', 'l2', 'inner_product')",
            name="ck_semantic_map_versions_distance",
        ),
        sa.CheckConstraint(
            "algorithm IN ('umap', 'pca', 'deterministic')",
            name="ck_semantic_map_versions_algorithm",
        ),
        sa.CheckConstraint(
            "status IN ('building', 'active', 'superseded', 'stale', 'failed')",
            name="ck_semantic_map_versions_status",
        ),
        sa.ForeignKeyConstraint(
            ["course_id", "user_id"],
            ["courses.id", "courses.user_id"],
            name="fk_semantic_map_versions_course_user",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["embedding_model_id", "dimensions"],
            ["embedding_models.id", "embedding_models.dimensions"],
            name="fk_semantic_map_versions_model_dimension",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "user_id", "course_id", name="uq_semantic_map_versions_scope"),
        sa.UniqueConstraint("course_id", "id", name="uq_semantic_map_versions_course_id"),
    )
    op.create_index(
        "ix_semantic_map_versions_course_status",
        "semantic_map_versions",
        ["user_id", "course_id", "status", "created_at"],
    )

    op.create_table(
        "semantic_map_points",
        sa.Column("map_version_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("course_id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("chunk_id", sa.String(length=255), nullable=False),
        sa.Column("x", sa.Float(precision=53), nullable=False),
        sa.Column("y", sa.Float(precision=53), nullable=False),
        sa.Column("document_name", sa.String(length=1024), nullable=False),
        sa.Column("excerpt", sa.String(length=512), nullable=False),
        sa.Column("locator_kind", sa.String(length=16), nullable=False),
        sa.Column("page_ordinal", sa.Integer(), nullable=False),
        sa.Column("chunk_ordinal", sa.Integer(), nullable=False),
        sa.Column("section_path", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.CheckConstraint(
            "x = x AND y = y AND x > '-Infinity'::double precision "
            "AND x < 'Infinity'::double precision "
            "AND y > '-Infinity'::double precision AND y < 'Infinity'::double precision",
            name="ck_semantic_map_points_finite_coordinates",
        ),
        sa.CheckConstraint("page_ordinal >= 1", name="ck_semantic_map_points_page_ordinal"),
        sa.CheckConstraint("chunk_ordinal >= 1", name="ck_semantic_map_points_chunk_ordinal"),
        sa.CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_semantic_map_points_content_hash",
        ),
        sa.ForeignKeyConstraint(
            ["map_version_id", "user_id", "course_id"],
            [
                "semantic_map_versions.id",
                "semantic_map_versions.user_id",
                "semantic_map_versions.course_id",
            ],
            name="fk_semantic_map_points_version_scope",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "course_id", "user_id"],
            ["documents.id", "documents.course_id", "documents.user_id"],
            name="fk_semantic_map_points_document_scope",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "revision_id"],
            ["document_revisions.document_id", "document_revisions.id"],
            name="fk_semantic_map_points_revision_document",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["chunk_id", "revision_id"],
            ["revision_chunks.id", "revision_chunks.revision_id"],
            name="fk_semantic_map_points_chunk_revision",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("map_version_id", "chunk_id"),
        sa.UniqueConstraint(
            "map_version_id", "chunk_id", name="uq_semantic_map_points_version_chunk"
        ),
    )
    op.create_index(
        "ix_semantic_map_points_version_document",
        "semantic_map_points",
        ["map_version_id", "document_id", "chunk_ordinal"],
    )
    op.create_index(
        "ix_semantic_map_points_course_document",
        "semantic_map_points",
        ["user_id", "course_id", "document_id"],
    )

    op.create_table(
        "semantic_map_current",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("course_id", sa.String(length=36), nullable=False),
        sa.Column("map_version_id", sa.String(length=36), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["course_id", "user_id"],
            ["courses.id", "courses.user_id"],
            name="fk_semantic_map_current_course_user",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["map_version_id", "user_id", "course_id"],
            [
                "semantic_map_versions.id",
                "semantic_map_versions.user_id",
                "semantic_map_versions.course_id",
            ],
            name="fk_semantic_map_current_version_scope",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "course_id"),
    )


def downgrade() -> None:
    op.drop_table("semantic_map_current")
    op.drop_index("ix_semantic_map_points_course_document", table_name="semantic_map_points")
    op.drop_index("ix_semantic_map_points_version_document", table_name="semantic_map_points")
    op.drop_table("semantic_map_points")
    op.drop_index("ix_semantic_map_versions_course_status", table_name="semantic_map_versions")
    op.drop_table("semantic_map_versions")
