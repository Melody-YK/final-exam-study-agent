from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from study_agent.identity.principal import AuthenticationMethod, Principal
from study_agent.infrastructure.db.migrations import upgrade_database
from study_agent.infrastructure.db.models import (
    KnowledgeDictionaryEntryModel,
    KnowledgeDictionaryJobModel,
)
from study_agent.infrastructure.db.session import Database
from study_agent.modules.courses.repository import CourseRepository


def _entry(
    *,
    user_id: str,
    course_id: str,
    version: int,
    status: str,
) -> KnowledgeDictionaryEntryModel:
    return KnowledgeDictionaryEntryModel(
        user_id=user_id,
        course_id=course_id,
        concept_key="concept:pipeline",
        version=version,
        status=status,
        source_fingerprint="a" * 64,
        prompt_version="knowledge-dictionary-v1",
        provider_alias="deepseek",
        provider_model="cheap-model",
        usage={},
    )


@pytest.mark.integration
async def test_knowledge_dictionary_schema_enforces_active_uniqueness(
    test_database_url: str,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="knowledge-dictionary-schema-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course = await CourseRepository(database).create(principal, "计算机系统结构")
    try:
        async with database.session(principal) as session:
            session.add(
                _entry(
                    user_id=course.user_id,
                    course_id=course.id,
                    version=1,
                    status="active",
                )
            )
            await session.flush()

            session.add(
                _entry(
                    user_id=course.user_id,
                    course_id=course.id,
                    version=2,
                    status="active",
                )
            )
            with pytest.raises(IntegrityError):
                await session.flush()
            await session.rollback()

        async with database.session(principal) as session:
            session.add(
                _entry(
                    user_id=course.user_id,
                    course_id=course.id,
                    version=2,
                    status="superseded",
                )
            )
            session.add(
                _entry(
                    user_id=course.user_id,
                    course_id=course.id,
                    version=3,
                    status="building",
                )
            )
            await session.flush()

            first_job = KnowledgeDictionaryJobModel(
                user_id=course.user_id,
                course_id=course.id,
                status="pending",
                source_fingerprint="b" * 64,
                requested_concept_keys=["concept:pipeline"],
                completed_concept_keys=[],
                failed_concepts=[],
            )
            second_job = KnowledgeDictionaryJobModel(
                user_id=course.user_id,
                course_id=course.id,
                status="running",
                source_fingerprint="b" * 64,
                requested_concept_keys=["concept:pipeline"],
                completed_concept_keys=[],
                failed_concepts=[],
                lease_owner_id="runner-1",
                lease_token_hash="c" * 64,
                lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
            )
            session.add(first_job)
            await session.flush()
            session.add(second_job)
            with pytest.raises(IntegrityError):
                await session.flush()
            await session.rollback()
    finally:
        await database.dispose()
