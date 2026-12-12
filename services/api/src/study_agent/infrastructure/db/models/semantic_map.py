"""Versioned, course-scoped semantic map projections."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from study_agent.infrastructure.db.base import Base
from study_agent.infrastructure.db.models.core import new_id


class SemanticMapVersionModel(Base):
    __tablename__ = "semantic_map_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["course_id", "user_id"],
            ["courses.id", "courses.user_id"],
            name="fk_semantic_map_versions_course_user",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["embedding_model_id", "dimensions"],
            ["embedding_models.id", "embedding_models.dimensions"],
            name="fk_semantic_map_versions_model_dimension",
            ondelete="RESTRICT",
        ),
        CheckConstraint("dimensions > 0", name="ck_semantic_map_versions_dimensions"),
        CheckConstraint("point_count >= 0", name="ck_semantic_map_versions_point_count"),
        CheckConstraint("attempt_count >= 0", name="ck_semantic_map_versions_attempt_count"),
        CheckConstraint(
            "source_generation >= 0",
            name="ck_semantic_map_versions_source_generation",
        ),
        CheckConstraint(
            "length(btrim(source_fingerprint_version)) > 0",
            name="ck_semantic_map_versions_fingerprint_version",
        ),
        CheckConstraint(
            "source_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_semantic_map_versions_source_fingerprint",
        ),
        UniqueConstraint("id", "user_id", "course_id", name="uq_semantic_map_versions_scope"),
        UniqueConstraint("course_id", "id", name="uq_semantic_map_versions_course_id"),
        CheckConstraint(
            "distance_function IN ('cosine', 'l2', 'inner_product')",
            name="ck_semantic_map_versions_distance",
        ),
        CheckConstraint(
            "algorithm IN ('umap', 'pca', 'deterministic')",
            name="ck_semantic_map_versions_algorithm",
        ),
        CheckConstraint(
            "status IN ('building', 'active', 'superseded', 'stale', 'failed')",
            name="ck_semantic_map_versions_status",
        ),
        Index(
            "ix_semantic_map_versions_course_status",
            "user_id",
            "course_id",
            "status",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    course_id: Mapped[str] = mapped_column(String(36), nullable=False)
    embedding_model_id: Mapped[str] = mapped_column(String(36), nullable=False)
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    distance_function: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_alias: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(255), nullable=False)
    contract_version: Mapped[str] = mapped_column(String(32), nullable=False)
    source_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    source_fingerprint_version: Mapped[str] = mapped_column(
        String(32), nullable=False, default="semantic-map-source-v1"
    )
    source_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    point_count: Mapped[int] = mapped_column(Integer, nullable=False)
    algorithm: Mapped[str] = mapped_column(String(32), nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(32), nullable=False)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    random_seed: Mapped[int | None] = mapped_column(Integer)
    bounds: Mapped[dict[str, float]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="building")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failure_code: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SemanticMapPointModel(Base):
    __tablename__ = "semantic_map_points"
    __table_args__ = (
        ForeignKeyConstraint(
            ["map_version_id", "user_id", "course_id"],
            [
                "semantic_map_versions.id",
                "semantic_map_versions.user_id",
                "semantic_map_versions.course_id",
            ],
            name="fk_semantic_map_points_version_scope",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_id", "course_id", "user_id"],
            ["documents.id", "documents.course_id", "documents.user_id"],
            name="fk_semantic_map_points_document_scope",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_id", "revision_id"],
            ["document_revisions.document_id", "document_revisions.id"],
            name="fk_semantic_map_points_revision_document",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["chunk_id", "revision_id"],
            ["revision_chunks.id", "revision_chunks.revision_id"],
            name="fk_semantic_map_points_chunk_revision",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "x = x AND y = y AND x > '-Infinity'::double precision "
            "AND x < 'Infinity'::double precision "
            "AND y > '-Infinity'::double precision AND y < 'Infinity'::double precision",
            name="ck_semantic_map_points_finite_coordinates",
        ),
        CheckConstraint("page_ordinal >= 1", name="ck_semantic_map_points_page_ordinal"),
        CheckConstraint("chunk_ordinal >= 1", name="ck_semantic_map_points_chunk_ordinal"),
        CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_semantic_map_points_content_hash",
        ),
        Index(
            "ix_semantic_map_points_version_document",
            "map_version_id",
            "document_id",
            "chunk_ordinal",
        ),
        Index(
            "ix_semantic_map_points_course_document",
            "user_id",
            "course_id",
            "document_id",
        ),
    )

    map_version_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    chunk_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    course_id: Mapped[str] = mapped_column(String(36), nullable=False)
    document_id: Mapped[str] = mapped_column(String(36), nullable=False)
    revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    x: Mapped[float] = mapped_column(Float(precision=53), nullable=False)
    y: Mapped[float] = mapped_column(Float(precision=53), nullable=False)
    document_name: Mapped[str] = mapped_column(String(1024), nullable=False)
    excerpt: Mapped[str] = mapped_column(String(512), nullable=False)
    locator_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    page_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    section_path: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)


class SemanticMapCurrentModel(Base):
    __tablename__ = "semantic_map_current"
    __table_args__ = (
        ForeignKeyConstraint(
            ["course_id", "user_id"],
            ["courses.id", "courses.user_id"],
            name="fk_semantic_map_current_course_user",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["map_version_id", "user_id", "course_id"],
            [
                "semantic_map_versions.id",
                "semantic_map_versions.user_id",
                "semantic_map_versions.course_id",
            ],
            name="fk_semantic_map_current_version_scope",
            ondelete="CASCADE",
        ),
    )

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    course_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    map_version_id: Mapped[str] = mapped_column(String(36), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SemanticMapSourceStateModel(Base):
    """Per-course semantic source generation used for fast freshness checks.

    Active source membership changes (activation, logical deletion, embedding
    replacement) advance `generation` in the same transaction as the mutation, so
    the read path can detect staleness without loading high-dimensional vectors.
    """

    __tablename__ = "semantic_map_source_states"
    __table_args__ = (
        ForeignKeyConstraint(
            ["course_id", "user_id"],
            ["courses.id", "courses.user_id"],
            name="fk_semantic_map_source_states_course_user",
            ondelete="CASCADE",
        ),
        CheckConstraint("generation >= 1", name="ck_semantic_map_source_states_generation"),
    )

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    course_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    generation: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class SemanticMapJobModel(Base):
    """Durable, course-scoped rebuild request for a semantic map version."""

    __tablename__ = "semantic_map_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["course_id", "user_id"],
            ["courses.id", "courses.user_id"],
            name="fk_semantic_map_jobs_course_user",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["map_version_id", "user_id", "course_id"],
            [
                "semantic_map_versions.id",
                "semantic_map_versions.user_id",
                "semantic_map_versions.course_id",
            ],
            name="fk_semantic_map_jobs_version_scope",
            ondelete="SET NULL",
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'retry_wait', 'succeeded', "
            "'stale', 'failed', 'cancelled')",
            name="ck_semantic_map_jobs_status",
        ),
        CheckConstraint(
            "action IN ('rebuild', 'invalidate_only')",
            name="ck_semantic_map_jobs_action",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_semantic_map_jobs_attempt_count"),
        CheckConstraint("max_attempts >= 1", name="ck_semantic_map_jobs_max_attempts"),
        CheckConstraint("lease_version >= 0", name="ck_semantic_map_jobs_lease_version"),
        CheckConstraint(
            "requested_source_generation >= 1",
            name="ck_semantic_map_jobs_requested_generation",
        ),
        CheckConstraint(
            "(status = 'running') = (lease_owner_id IS NOT NULL "
            "AND lease_token_hash IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="ck_semantic_map_jobs_lease_shape",
        ),
        Index(
            "ix_semantic_map_jobs_claim",
            "status",
            "available_at",
            "created_at",
        ),
        Index(
            "ix_semantic_map_jobs_scope_status",
            "user_id",
            "course_id",
            "status",
            "created_at",
        ),
        Index(
            "uq_semantic_map_jobs_active",
            "user_id",
            "course_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'running', 'retry_wait')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    course_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False, default="rebuild")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    requested_source_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_embedding_model_id: Mapped[str | None] = mapped_column(String(36))
    map_version_id: Mapped[str | None] = mapped_column(String(36))
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    lease_owner_id: Mapped[str | None] = mapped_column(String(128))
    lease_token_hash: Mapped[str | None] = mapped_column(String(64))
    lease_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


__all__ = [
    "SemanticMapCurrentModel",
    "SemanticMapJobModel",
    "SemanticMapPointModel",
    "SemanticMapSourceStateModel",
    "SemanticMapVersionModel",
]
