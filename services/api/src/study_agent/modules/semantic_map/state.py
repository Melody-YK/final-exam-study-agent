"""Semantic map source generation: fast freshness for the active embedding set.

Lock discipline: the source-state row is always the *last* lock a mutating
transaction acquires (a leaf lock). Activation, publication, and deletion hold
their course/document/version locks before calling in, and never wait for
another lock while holding the state row, so no lock cycle can form.
"""

from __future__ import annotations

from typing import cast

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from study_agent.infrastructure.db.models import SemanticMapSourceStateModel


async def _locked_state(
    session: AsyncSession,
    *,
    user_id: str,
    course_id: str,
) -> SemanticMapSourceStateModel | None:
    return cast(
        SemanticMapSourceStateModel | None,
        await session.scalar(
            select(SemanticMapSourceStateModel)
            .where(
                SemanticMapSourceStateModel.user_id == user_id,
                SemanticMapSourceStateModel.course_id == course_id,
            )
            .with_for_update()
        ),
    )


async def read_source_generation(
    session: AsyncSession,
    *,
    user_id: str,
    course_id: str,
    for_update: bool = False,
) -> int | None:
    """Return the current generation, or None when the course state is uninitialized."""

    statement = select(SemanticMapSourceStateModel).where(
        SemanticMapSourceStateModel.user_id == user_id,
        SemanticMapSourceStateModel.course_id == course_id,
    )
    if for_update:
        statement = statement.with_for_update()
    state = await session.scalar(statement)
    return None if state is None else state.generation


async def ensure_source_generation(
    session: AsyncSession,
    *,
    user_id: str,
    course_id: str,
) -> int:
    """Idempotently initialize generation 1 for a course whose source set is known.

    Only explicit course setup/backfill may call this. A plain read must not
    create state, otherwise a missing row would silently look fresh.
    """

    state = await _locked_state(session, user_id=user_id, course_id=course_id)
    if state is not None:
        return state.generation
    created = SemanticMapSourceStateModel(user_id=user_id, course_id=course_id, generation=1)
    session.add(created)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError:
        state = await _locked_state(session, user_id=user_id, course_id=course_id)
        if state is None:
            raise
        return state.generation
    return 1


async def advance_source_generation(
    session: AsyncSession,
    *,
    user_id: str,
    course_id: str,
) -> int:
    """Advance the generation inside the mutating transaction.

    Called after the caller has applied its own change (activation pointer,
    logical deletion, embedding replacement), so the new generation is visible
    only when the mutation itself commits.
    """

    state = await _locked_state(session, user_id=user_id, course_id=course_id)
    if state is None:
        return await ensure_source_generation(session, user_id=user_id, course_id=course_id)
    state.generation += 1
    await session.flush()
    return state.generation


__all__ = [
    "advance_source_generation",
    "ensure_source_generation",
    "read_source_generation",
]
