"""add the global content-addressed embedding cache

Revision ID: 20260913_0023
Revises: 20260805_0022
Create Date: 2026-09-13 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR

revision: str = "20260913_0023"
down_revision: str | None = "20260805_0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "embedding_cache",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("embedding_model_id", sa.String(length=36), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("embedding", VECTOR(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("dimensions > 0", name="ck_embedding_cache_dimensions"),
        sa.CheckConstraint(
            "vector_dims(embedding) = dimensions",
            name="ck_embedding_cache_vector_dimensions",
        ),
        sa.CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_embedding_cache_content_hash",
        ),
        sa.ForeignKeyConstraint(
            ["embedding_model_id", "dimensions"],
            ["embedding_models.id", "embedding_models.dimensions"],
            name="fk_embedding_cache_model_dimension",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "embedding_model_id", "content_sha256", name="uq_embedding_cache_model_content"
        ),
    )
    op.create_index(
        "ix_embedding_cache_model_content",
        "embedding_cache",
        ["embedding_model_id", "content_sha256"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_embedding_cache_model_content", table_name="embedding_cache")
    op.drop_table("embedding_cache")
