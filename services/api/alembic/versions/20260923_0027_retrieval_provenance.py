"""add candidate round origins to retrieval snapshots

Revision ID: 20260923_0027
Revises: 20260922_0026
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260923_0027"
down_revision: str | None = "20260922_0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "retrieval_snapshots",
        sa.Column(
            "candidate_round_origins",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("retrieval_snapshots", "candidate_round_origins")
