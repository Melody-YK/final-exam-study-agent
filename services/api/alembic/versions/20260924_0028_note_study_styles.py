"""allow concept primer and exam practice note styles

Revision ID: 20260924_0028
Revises: 20260923_0027
Create Date: 2026-09-24 10:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20260924_0028"
down_revision: str | None = "20260923_0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD = "style IN ('exam_focus', 'outline', 'complete')"
_NEW = "style IN ('exam_focus', 'outline', 'complete', 'concept_primer', 'exam_practice')"


def upgrade() -> None:
    op.drop_constraint(
        "ck_note_generation_batches_style",
        "note_generation_batches",
        type_="check",
    )
    op.create_check_constraint(
        "ck_note_generation_batches_style",
        "note_generation_batches",
        _NEW,
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_note_generation_batches_style",
        "note_generation_batches",
        type_="check",
    )
    op.create_check_constraint(
        "ck_note_generation_batches_style",
        "note_generation_batches",
        _OLD,
    )
