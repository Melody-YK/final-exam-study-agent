"""add durable semantic map rebuild jobs

Revision ID: 20260922_0026
Revises: 20260922_0025
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260922_0026"
down_revision: str | None = "20260922_0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ACTIVE_STATUSES = "status IN ('pending', 'running', 'retry_wait')"


def upgrade() -> None:
    op.create_table(
        "semantic_map_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("course_id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=32), server_default="rebuild", nullable=False),
        sa.Column("status", sa.String(length=32), server_default="pending", nullable=False),
        sa.Column("requested_source_generation", sa.Integer(), nullable=False),
        sa.Column("requested_embedding_model_id", sa.String(length=36), nullable=True),
        sa.Column("map_version_id", sa.String(length=36), nullable=True),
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
            "status IN ('pending', 'running', 'retry_wait', 'succeeded', "
            "'stale', 'failed', 'cancelled')",
            name="ck_semantic_map_jobs_status",
        ),
        sa.CheckConstraint(
            "action IN ('rebuild', 'invalidate_only')",
            name="ck_semantic_map_jobs_action",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_semantic_map_jobs_attempt_count"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_semantic_map_jobs_max_attempts"),
        sa.CheckConstraint("lease_version >= 0", name="ck_semantic_map_jobs_lease_version"),
        sa.CheckConstraint(
            "requested_source_generation >= 1",
            name="ck_semantic_map_jobs_requested_generation",
        ),
        sa.CheckConstraint(
            "(status = 'running') = (lease_owner_id IS NOT NULL "
            "AND lease_token_hash IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="ck_semantic_map_jobs_lease_shape",
        ),
        sa.ForeignKeyConstraint(
            ["course_id", "user_id"],
            ["courses.id", "courses.user_id"],
            name="fk_semantic_map_jobs_course_user",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["map_version_id", "user_id", "course_id"],
            [
                "semantic_map_versions.id",
                "semantic_map_versions.user_id",
                "semantic_map_versions.course_id",
            ],
            name="fk_semantic_map_jobs_version_scope",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_semantic_map_jobs_claim",
        "semantic_map_jobs",
        ["status", "available_at", "created_at"],
    )
    op.create_index(
        "ix_semantic_map_jobs_scope_status",
        "semantic_map_jobs",
        ["user_id", "course_id", "status", "created_at"],
    )
    op.create_index(
        "uq_semantic_map_jobs_active",
        "semantic_map_jobs",
        ["user_id", "course_id"],
        unique=True,
        postgresql_where=sa.text(_ACTIVE_STATUSES),
    )


def downgrade() -> None:
    op.drop_index("uq_semantic_map_jobs_active", table_name="semantic_map_jobs")
    op.drop_index("ix_semantic_map_jobs_scope_status", table_name="semantic_map_jobs")
    op.drop_index("ix_semantic_map_jobs_claim", table_name="semantic_map_jobs")
    op.drop_table("semantic_map_jobs")
