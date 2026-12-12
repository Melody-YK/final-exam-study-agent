from uuid import uuid4

import pytest
from sqlalchemy import select

from services.api.tests.integration.retrieval_helpers import seed_document_revision
from study_agent.identity.principal import AuthenticationMethod, Principal
from study_agent.infrastructure.db.migrations import upgrade_database
from study_agent.infrastructure.db.models import (
    ChunkEmbeddingModel,
    CourseModel,
    EmbeddingModelModel,
    SemanticMapCurrentModel,
    UserModel,
)
from study_agent.infrastructure.db.session import Database
from study_agent.modules.semantic_map import (
    SemanticMapModelSpec,
    SemanticMapNotFound,
    SemanticMapRepository,
    SemanticMapService,
)

pytestmark = pytest.mark.integration


def _principal(subject: str) -> Principal:
    return Principal(subject=subject, authentication_method=AuthenticationMethod.LOCAL)


async def _seed_course(
    database: Database,
    principal: Principal,
    *,
    vector_count: int = 3,
) -> tuple[str, SemanticMapModelSpec, tuple[str, ...]]:
    course_id = str(uuid4())
    user_id = str(uuid4())
    model_id = str(uuid4())
    async with database.session(principal) as session:
        session.add(
            UserModel(
                id=user_id,
                subject=principal.subject,
                authentication_method=principal.authentication_method.value,
            )
        )
        await session.flush()
        session.add(
            CourseModel(
                id=course_id,
                user_id=user_id,
                title="Semantic map test",
                lifecycle="active",
                row_version=1,
            )
        )
        session.add(
            EmbeddingModelModel(
                id=model_id,
                provider_alias="test-provider",
                model_name="test-model",
                dimensions=3,
                distance_function="cosine",
                contract_version="1",
                status="active",
            )
        )
        await session.flush()
        seeded = await seed_document_revision(
            session,
            user_id=user_id,
            course_id=course_id,
            text_chunks=["virtual memory", "page replacement", "process scheduling"],
            active=True,
            preview=False,
        )
        vectors = ([1.0, 0.0, 0.0], [0.9, 0.1, 0.0], [0.0, 1.0, 0.0])
        for chunk_id, vector in zip(seeded.chunk_ids[:vector_count], vectors, strict=False):
            session.add(
                ChunkEmbeddingModel(
                    id=str(uuid4()),
                    user_id=user_id,
                    course_id=course_id,
                    document_id=seeded.document_id,
                    revision_id=seeded.revision_id,
                    chunk_id=chunk_id,
                    embedding_model_id=model_id,
                    dimensions=3,
                    embedding=vector,
                )
            )
    return (
        course_id,
        SemanticMapModelSpec(
            id=model_id,
            provider="test-provider",
            model="test-model",
            dimensions=3,
            distance="cosine",
            contract_version="1",
        ),
        seeded.chunk_ids,
    )


async def test_semantic_map_build_publish_and_stale_fail_closed(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-owner")
    course_id, model, chunk_ids = await _seed_course(database, owner)
    repository = SemanticMapRepository(database)
    service = SemanticMapService(repository)
    try:
        semantic_map = await service.build_course_map(owner, course_id, model=model)

        assert semantic_map.status == "ready"
        assert semantic_map.point_count == 3
        assert {point.chunk_id for point in semantic_map.points} == set(chunk_ids)
        async with database.session(owner) as session:
            assert await session.scalar(
                select(SemanticMapCurrentModel).where(
                    SemanticMapCurrentModel.course_id == course_id
                )
            )

        async with database.session(owner) as session:
            embedding = await session.scalar(
                select(ChunkEmbeddingModel).where(ChunkEmbeddingModel.chunk_id == chunk_ids[0])
            )
            assert embedding is not None
            await session.delete(embedding)

        stale = await service.get_course_map(owner, course_id)
        assert stale.status == "stale"
        assert stale.point_count == 0
        assert stale.points == ()
    finally:
        await database.dispose()


async def test_semantic_map_enforces_principal_scope_and_full_embedding_coverage(
    test_database_url: str,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-owner")
    outsider = _principal("semantic-map-outsider")
    course_id, model, _ = await _seed_course(database, owner, vector_count=2)
    repository = SemanticMapRepository(database)
    try:
        source = await repository.load_source(owner, course_id, model=model)
        assert not source.complete
        assert len(source.missing_chunk_ids) == 1
        with pytest.raises(SemanticMapNotFound):
            await repository.read_current_state(outsider, course_id)
    finally:
        await database.dispose()
