"""add versioned, evidence-backed course knowledge dictionary

Revision ID: 20261113_0029
Revises: 20260924_0028
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261113_0029"
down_revision: str | None = "20260924_0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ACTIVE_ENTRY = "status = 'active'"
_ACTIVE_JOB = "status IN ('pending', 'running', 'retry_wait')"


def upgrade() -> None:
    op.create_table(
        "knowledge_dictionary_entries",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("course_id", sa.String(length=36), nullable=False),
        sa.Column("concept_key", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="building", nullable=False),
        sa.Column("source_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("prompt_version", sa.String(length=64), nullable=False),
        sa.Column("provider_alias", sa.String(length=64), nullable=False),
        sa.Column("provider_model", sa.String(length=255), nullable=False),
        sa.Column(
            "usage",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("failure_code", sa.String(length=128), nullable=True),
        sa.Column("failure_summary", sa.String(length=512), nullable=True),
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
        sa.CheckConstraint("version >= 1", name="ck_knowledge_dictionary_entries_version"),
        sa.CheckConstraint(
            "status IN ('building', 'active', 'superseded', 'stale', 'failed')",
            name="ck_knowledge_dictionary_entries_status",
        ),
        sa.CheckConstraint(
            "source_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_knowledge_dictionary_entries_fingerprint",
        ),
        sa.CheckConstraint(
            "length(btrim(concept_key)) > 0",
            name="ck_knowledge_dictionary_entries_concept_key",
        ),
        sa.CheckConstraint(
            "length(btrim(prompt_version)) > 0",
            name="ck_knowledge_dictionary_entries_prompt_version",
        ),
        sa.ForeignKeyConstraint(
            ["course_id", "user_id"],
            ["courses.id", "courses.user_id"],
            name="fk_knowledge_dictionary_entries_course_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "course_id",
            "concept_key",
            "version",
            name="uq_knowledge_dictionary_entries_version",
        ),
        sa.UniqueConstraint(
            "id",
            "user_id",
            "course_id",
            name="uq_knowledge_dictionary_entries_scope",
        ),
    )
    op.create_index(
        "ix_knowledge_dictionary_entries_course_concept",
        "knowledge_dictionary_entries",
        ["user_id", "course_id", "concept_key", "version"],
    )
    op.create_index(
        "uq_knowledge_dictionary_entries_active",
        "knowledge_dictionary_entries",
        ["course_id", "concept_key"],
        unique=True,
        postgresql_where=sa.text(_ACTIVE_ENTRY),
    )

    op.create_table(
        "knowledge_dictionary_claims",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("entry_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("course_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("text", sa.String(length=4000), nullable=False),
        sa.Column("constraint_kind", sa.String(length=32), nullable=True),
        sa.Column("relation_type", sa.String(length=32), nullable=True),
        sa.Column("target_concept_key", sa.String(length=128), nullable=True),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('alias', 'definition', 'scope', 'prerequisite', 'common_question', "
            "'constraint', 'relation')",
            name="ck_knowledge_dictionary_claims_kind",
        ),
        sa.CheckConstraint(
            "constraint_kind IS NULL OR constraint_kind IN "
            "('applicability', 'calculation', 'misconception', 'boundary')",
            name="ck_knowledge_dictionary_claims_constraint_kind",
        ),
        sa.CheckConstraint(
            "relation_type IS NULL OR relation_type IN "
            "('broader', 'narrower', 'prerequisite', 'measure', 'mechanism', "
            "'contrast', 'related')",
            name="ck_knowledge_dictionary_claims_relation_type",
        ),
        sa.CheckConstraint(
            "(kind = 'relation') = (relation_type IS NOT NULL AND target_concept_key IS NOT NULL)",
            name="ck_knowledge_dictionary_claims_relation_shape",
        ),
        sa.CheckConstraint(
            "(kind = 'constraint') = (constraint_kind IS NOT NULL)",
            name="ck_knowledge_dictionary_claims_constraint_shape",
        ),
        sa.CheckConstraint(
            "ordinal >= 0",
            name="ck_knowledge_dictionary_claims_ordinal_nonnegative",
        ),
        sa.CheckConstraint("length(btrim(text)) > 0", name="ck_knowledge_dictionary_claims_text"),
        sa.ForeignKeyConstraint(
            ["entry_id", "user_id", "course_id"],
            [
                "knowledge_dictionary_entries.id",
                "knowledge_dictionary_entries.user_id",
                "knowledge_dictionary_entries.course_id",
            ],
            name="fk_knowledge_dictionary_claims_entry_scope",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("entry_id", "ordinal", name="uq_knowledge_dictionary_claims_ordinal"),
        sa.UniqueConstraint(
            "id",
            "user_id",
            "course_id",
            name="uq_knowledge_dictionary_claims_scope",
        ),
    )
    op.create_index(
        "uq_knowledge_dictionary_claims_definition",
        "knowledge_dictionary_claims",
        ["entry_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'definition'"),
    )

    op.create_table(
        "knowledge_dictionary_claim_evidence",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("claim_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("course_id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("chunk_id", sa.String(length=255), nullable=False),
        sa.Column("document_name", sa.String(length=1024), nullable=False),
        sa.Column("locator_kind", sa.String(length=16), nullable=False),
        sa.Column("page_ordinal", sa.Integer(), nullable=False),
        sa.Column(
            "section_path",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("chunk_ordinal", sa.Integer(), nullable=False),
        sa.Column("quote", sa.String(length=4000), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.CheckConstraint("page_ordinal >= 1", name="ck_knowledge_dictionary_evidence_page"),
        sa.CheckConstraint(
            "chunk_ordinal >= 1",
            name="ck_knowledge_dictionary_evidence_chunk_ordinal",
        ),
        sa.CheckConstraint(
            "locator_kind IN ('page', 'slide', 'section')",
            name="ck_knowledge_dictionary_evidence_locator",
        ),
        sa.CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_knowledge_dictionary_evidence_hash",
        ),
        sa.CheckConstraint(
            "length(btrim(quote)) > 0",
            name="ck_knowledge_dictionary_evidence_quote",
        ),
        sa.ForeignKeyConstraint(
            ["claim_id", "user_id", "course_id"],
            [
                "knowledge_dictionary_claims.id",
                "knowledge_dictionary_claims.user_id",
                "knowledge_dictionary_claims.course_id",
            ],
            name="fk_knowledge_dictionary_claim_evidence_claim_scope",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "course_id", "user_id"],
            ["documents.id", "documents.course_id", "documents.user_id"],
            name="fk_knowledge_dictionary_claim_evidence_document_scope",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "revision_id"],
            ["document_revisions.document_id", "document_revisions.id"],
            name="fk_knowledge_dictionary_claim_evidence_revision",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["chunk_id", "revision_id"],
            ["revision_chunks.id", "revision_chunks.revision_id"],
            name="fk_knowledge_dictionary_claim_evidence_chunk",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "claim_id",
            "ordinal",
            name="uq_knowledge_dictionary_evidence_ordinal",
        ),
    )
    op.create_index(
        "ix_knowledge_dictionary_evidence_claim",
        "knowledge_dictionary_claim_evidence",
        ["claim_id", "ordinal"],
    )

    op.create_table(
        "knowledge_dictionary_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("course_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="pending", nullable=False),
        sa.Column("source_fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "requested_concept_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "completed_concept_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "failed_concepts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("lease_owner_id", sa.String(length=128), nullable=True),
        sa.Column("lease_token_hash", sa.String(length=64), nullable=True),
        sa.Column("lease_version", sa.Integer(), server_default="0", nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'retry_wait', 'partial_success', "
            "'succeeded', 'stale', 'failed', 'cancelled')",
            name="ck_knowledge_dictionary_jobs_status",
        ),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name="ck_knowledge_dictionary_jobs_attempt_count",
        ),
        sa.CheckConstraint("max_attempts >= 1", name="ck_knowledge_dictionary_jobs_max_attempts"),
        sa.CheckConstraint(
            "lease_version >= 0",
            name="ck_knowledge_dictionary_jobs_lease_version",
        ),
        sa.CheckConstraint(
            "source_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_knowledge_dictionary_jobs_fingerprint",
        ),
        sa.CheckConstraint(
            "(status = 'running') = (lease_owner_id IS NOT NULL "
            "AND lease_token_hash IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="ck_knowledge_dictionary_jobs_lease_shape",
        ),
        sa.ForeignKeyConstraint(
            ["course_id", "user_id"],
            ["courses.id", "courses.user_id"],
            name="fk_knowledge_dictionary_jobs_course_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_knowledge_dictionary_jobs_claim",
        "knowledge_dictionary_jobs",
        ["status", "available_at", "created_at"],
    )
    op.create_index(
        "ix_knowledge_dictionary_jobs_scope_status",
        "knowledge_dictionary_jobs",
        ["user_id", "course_id", "status", "created_at"],
    )
    op.create_index(
        "uq_knowledge_dictionary_jobs_active",
        "knowledge_dictionary_jobs",
        ["user_id", "course_id"],
        unique=True,
        postgresql_where=sa.text(_ACTIVE_JOB),
    )


def downgrade() -> None:
    op.drop_index("uq_knowledge_dictionary_jobs_active", table_name="knowledge_dictionary_jobs")
    op.drop_index(
        "ix_knowledge_dictionary_jobs_scope_status",
        table_name="knowledge_dictionary_jobs",
    )
    op.drop_index("ix_knowledge_dictionary_jobs_claim", table_name="knowledge_dictionary_jobs")
    op.drop_table("knowledge_dictionary_jobs")

    op.drop_index(
        "ix_knowledge_dictionary_evidence_claim",
        table_name="knowledge_dictionary_claim_evidence",
    )
    op.drop_table("knowledge_dictionary_claim_evidence")

    op.drop_index(
        "uq_knowledge_dictionary_claims_definition",
        table_name="knowledge_dictionary_claims",
    )
    op.drop_table("knowledge_dictionary_claims")

    op.drop_index(
        "uq_knowledge_dictionary_entries_active",
        table_name="knowledge_dictionary_entries",
    )
    op.drop_index(
        "ix_knowledge_dictionary_entries_course_concept",
        table_name="knowledge_dictionary_entries",
    )
    op.drop_table("knowledge_dictionary_entries")
