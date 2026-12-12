"""Versioned, evidence-backed course dictionary entries and generation jobs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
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

_ACTIVE_ENTRY_STATUS = "status = 'active'"
_ACTIVE_JOB_STATUSES = "status IN ('pending', 'running', 'retry_wait')"


class KnowledgeDictionaryEntryModel(Base):
    __tablename__ = "knowledge_dictionary_entries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["course_id", "user_id"],
            ["courses.id", "courses.user_id"],
            name="fk_knowledge_dictionary_entries_course_user",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "course_id",
            "concept_key",
            "version",
            name="uq_knowledge_dictionary_entries_version",
        ),
        UniqueConstraint(
            "id",
            "user_id",
            "course_id",
            name="uq_knowledge_dictionary_entries_scope",
        ),
        CheckConstraint("version >= 1", name="ck_knowledge_dictionary_entries_version"),
        CheckConstraint(
            "status IN ('building', 'active', 'superseded', 'stale', 'failed')",
            name="ck_knowledge_dictionary_entries_status",
        ),
        CheckConstraint(
            "source_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_knowledge_dictionary_entries_fingerprint",
        ),
        CheckConstraint(
            "length(btrim(concept_key)) > 0",
            name="ck_knowledge_dictionary_entries_concept_key",
        ),
        CheckConstraint(
            "length(btrim(prompt_version)) > 0",
            name="ck_knowledge_dictionary_entries_prompt_version",
        ),
        Index(
            "ix_knowledge_dictionary_entries_course_concept",
            "user_id",
            "course_id",
            "concept_key",
            "version",
        ),
        Index(
            "uq_knowledge_dictionary_entries_active",
            "course_id",
            "concept_key",
            unique=True,
            postgresql_where=text(_ACTIVE_ENTRY_STATUS),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    course_id: Mapped[str] = mapped_column(String(36), nullable=False)
    concept_key: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="building")
    source_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_alias: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_model: Mapped[str] = mapped_column(String(255), nullable=False)
    usage: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    failure_code: Mapped[str | None] = mapped_column(String(128))
    failure_summary: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class KnowledgeDictionaryClaimModel(Base):
    __tablename__ = "knowledge_dictionary_claims"
    __table_args__ = (
        ForeignKeyConstraint(
            ["entry_id", "user_id", "course_id"],
            [
                "knowledge_dictionary_entries.id",
                "knowledge_dictionary_entries.user_id",
                "knowledge_dictionary_entries.course_id",
            ],
            name="fk_knowledge_dictionary_claims_entry_scope",
            ondelete="CASCADE",
        ),
        UniqueConstraint("entry_id", "ordinal", name="uq_knowledge_dictionary_claims_ordinal"),
        UniqueConstraint(
            "id",
            "user_id",
            "course_id",
            name="uq_knowledge_dictionary_claims_scope",
        ),
        CheckConstraint(
            "kind IN ('alias', 'definition', 'scope', 'prerequisite', 'common_question', "
            "'constraint', 'relation')",
            name="ck_knowledge_dictionary_claims_kind",
        ),
        CheckConstraint(
            "constraint_kind IS NULL OR constraint_kind IN "
            "('applicability', 'calculation', 'misconception', 'boundary')",
            name="ck_knowledge_dictionary_claims_constraint_kind",
        ),
        CheckConstraint(
            "relation_type IS NULL OR relation_type IN "
            "('broader', 'narrower', 'prerequisite', 'measure', 'mechanism', "
            "'contrast', 'related')",
            name="ck_knowledge_dictionary_claims_relation_type",
        ),
        CheckConstraint(
            "(kind = 'relation') = (relation_type IS NOT NULL AND target_concept_key IS NOT NULL)",
            name="ck_knowledge_dictionary_claims_relation_shape",
        ),
        CheckConstraint(
            "(kind = 'constraint') = (constraint_kind IS NOT NULL)",
            name="ck_knowledge_dictionary_claims_constraint_shape",
        ),
        CheckConstraint("ordinal >= 0", name="ck_knowledge_dictionary_claims_ordinal_nonnegative"),
        CheckConstraint("length(btrim(text)) > 0", name="ck_knowledge_dictionary_claims_text"),
        Index(
            "uq_knowledge_dictionary_claims_definition",
            "entry_id",
            unique=True,
            postgresql_where=text("kind = 'definition'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    entry_id: Mapped[str] = mapped_column(String(36), nullable=False)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    course_id: Mapped[str] = mapped_column(String(36), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    text: Mapped[str] = mapped_column(String(4000), nullable=False)
    constraint_kind: Mapped[str | None] = mapped_column(String(32))
    relation_type: Mapped[str | None] = mapped_column(String(32))
    target_concept_key: Mapped[str | None] = mapped_column(String(128))
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)


class KnowledgeDictionaryClaimEvidenceModel(Base):
    __tablename__ = "knowledge_dictionary_claim_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["claim_id", "user_id", "course_id"],
            [
                "knowledge_dictionary_claims.id",
                "knowledge_dictionary_claims.user_id",
                "knowledge_dictionary_claims.course_id",
            ],
            name="fk_knowledge_dictionary_claim_evidence_claim_scope",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_id", "course_id", "user_id"],
            ["documents.id", "documents.course_id", "documents.user_id"],
            name="fk_knowledge_dictionary_claim_evidence_document_scope",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_id", "revision_id"],
            ["document_revisions.document_id", "document_revisions.id"],
            name="fk_knowledge_dictionary_claim_evidence_revision",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["chunk_id", "revision_id"],
            ["revision_chunks.id", "revision_chunks.revision_id"],
            name="fk_knowledge_dictionary_claim_evidence_chunk",
            ondelete="CASCADE",
        ),
        UniqueConstraint("claim_id", "ordinal", name="uq_knowledge_dictionary_evidence_ordinal"),
        CheckConstraint("page_ordinal >= 1", name="ck_knowledge_dictionary_evidence_page"),
        CheckConstraint(
            "chunk_ordinal >= 1",
            name="ck_knowledge_dictionary_evidence_chunk_ordinal",
        ),
        CheckConstraint(
            "locator_kind IN ('page', 'slide', 'section')",
            name="ck_knowledge_dictionary_evidence_locator",
        ),
        CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_knowledge_dictionary_evidence_hash",
        ),
        CheckConstraint("length(btrim(quote)) > 0", name="ck_knowledge_dictionary_evidence_quote"),
        Index(
            "ix_knowledge_dictionary_evidence_claim",
            "claim_id",
            "ordinal",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    claim_id: Mapped[str] = mapped_column(String(36), nullable=False)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    course_id: Mapped[str] = mapped_column(String(36), nullable=False)
    document_id: Mapped[str] = mapped_column(String(36), nullable=False)
    revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    chunk_id: Mapped[str] = mapped_column(String(255), nullable=False)
    document_name: Mapped[str] = mapped_column(String(1024), nullable=False)
    locator_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    page_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    section_path: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    chunk_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    quote: Mapped[str] = mapped_column(String(4000), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)


class KnowledgeDictionaryJobModel(Base):
    __tablename__ = "knowledge_dictionary_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["course_id", "user_id"],
            ["courses.id", "courses.user_id"],
            name="fk_knowledge_dictionary_jobs_course_user",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'retry_wait', 'partial_success', "
            "'succeeded', 'stale', 'failed', 'cancelled')",
            name="ck_knowledge_dictionary_jobs_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_knowledge_dictionary_jobs_attempt_count"),
        CheckConstraint("max_attempts >= 1", name="ck_knowledge_dictionary_jobs_max_attempts"),
        CheckConstraint("lease_version >= 0", name="ck_knowledge_dictionary_jobs_lease_version"),
        CheckConstraint(
            "source_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_knowledge_dictionary_jobs_fingerprint",
        ),
        CheckConstraint(
            "(status = 'running') = (lease_owner_id IS NOT NULL "
            "AND lease_token_hash IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="ck_knowledge_dictionary_jobs_lease_shape",
        ),
        Index(
            "ix_knowledge_dictionary_jobs_claim",
            "status",
            "available_at",
            "created_at",
        ),
        Index(
            "ix_knowledge_dictionary_jobs_scope_status",
            "user_id",
            "course_id",
            "status",
            "created_at",
        ),
        Index(
            "uq_knowledge_dictionary_jobs_active",
            "user_id",
            "course_id",
            unique=True,
            postgresql_where=text(_ACTIVE_JOB_STATUSES),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    course_id: Mapped[str] = mapped_column(String(36), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    source_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    requested_concept_keys: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    completed_concept_keys: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    failed_concepts: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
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
    "KnowledgeDictionaryClaimEvidenceModel",
    "KnowledgeDictionaryClaimModel",
    "KnowledgeDictionaryEntryModel",
    "KnowledgeDictionaryJobModel",
]
