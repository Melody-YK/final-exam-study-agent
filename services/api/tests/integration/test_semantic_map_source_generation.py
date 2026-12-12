from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from services.api.tests.integration.test_semantic_map import _principal, _seed_course
from study_agent.infrastructure.db.migrations import upgrade_database
from study_agent.infrastructure.db.models import SemanticMapCurrentModel, UserModel
from study_agent.infrastructure.db.session import Database
from study_agent.modules.semantic_map import (
    REASON_INCOMPLETE_EMBEDDINGS,
    REASON_NO_ACTIVE_EMBEDDINGS,
    REASON_SOURCE_CHANGED,
    REASON_SOURCE_STATE_INITIALIZATION_REQUIRED,
    SemanticMapBuildUnavailable,
    SemanticMapRepository,
    SemanticMapService,
    SemanticMapSourceChanged,
)
from study_agent.modules.semantic_map.state import (
    advance_source_generation,
    ensure_source_generation,
    read_source_generation,
)

pytestmark = pytest.mark.integration


class _StatementCapture:
    """Record every SQL statement issued while the context is open."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    def __enter__(self) -> "_StatementCapture":
        event.listen(Engine, "before_cursor_execute", self._capture)
        return self

    def __exit__(self, *exc_info: object) -> None:
        event.remove(Engine, "before_cursor_execute", self._capture)

    def _capture(
        self,
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        self.statements.append(statement)

    def mentioning(self, needle: str) -> list[str]:
        return [statement for statement in self.statements if needle in statement]


async def test_source_generation_is_idempotent_and_monotonic(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-owner")
    course_id, _, _ = await _seed_course(database, owner, vector_count=0)
    try:
        async with database.session(owner) as session:
            user_id = await session.scalar(
                UserModel.__table__.select().with_only_columns(UserModel.id)
            )
            assert user_id is not None
            assert (
                await read_source_generation(session, user_id=user_id, course_id=course_id) is None
            )
            assert (
                await ensure_source_generation(session, user_id=user_id, course_id=course_id) == 1
            )
            assert (
                await ensure_source_generation(session, user_id=user_id, course_id=course_id) == 1
            )
            assert (
                await advance_source_generation(session, user_id=user_id, course_id=course_id) == 2
            )
            assert await read_source_generation(session, user_id=user_id, course_id=course_id) == 2
    finally:
        await database.dispose()


async def test_uninitialized_source_state_never_looks_ready(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-owner")
    course_id, _, _ = await _seed_course(database, owner)
    service = SemanticMapService(SemanticMapRepository(database))
    try:
        semantic_map = await service.get_course_map(owner, course_id)
        assert semantic_map.status == "not_ready"
        assert semantic_map.reason_code == REASON_SOURCE_STATE_INITIALIZATION_REQUIRED
        assert semantic_map.points == ()
    finally:
        await database.dispose()


async def test_map_read_never_selects_stored_vectors(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-owner")
    course_id, model, _ = await _seed_course(database, owner)
    service = SemanticMapService(SemanticMapRepository(database))
    try:
        assert (await service.build_course_map(owner, course_id, model=model)).status == "ready"

        with _StatementCapture() as capture:
            semantic_map = await service.get_course_map(owner, course_id)

        assert semantic_map.status == "ready"
        assert semantic_map.point_count == 3
        embedding_selects = [
            statement
            for statement in capture.mentioning("chunk_embeddings")
            if "count(" not in statement
        ]
        assert embedding_selects == [], "read path must not load embedding rows or vectors"
        assert capture.mentioning("embedding_cache") == []
    finally:
        await database.dispose()


async def test_generation_advance_makes_published_map_stale(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-owner")
    course_id, model, _ = await _seed_course(database, owner)
    repository = SemanticMapRepository(database)
    service = SemanticMapService(repository)
    try:
        assert (await service.build_course_map(owner, course_id, model=model)).status == "ready"
        async with database.session(owner) as session:
            state = await session.scalar(
                SemanticMapCurrentModel.__table__.select().with_only_columns(
                    SemanticMapCurrentModel.user_id
                )
            )
            assert state is not None
        async with database.session(owner) as session:
            await advance_source_generation(session, user_id=state, course_id=course_id)

        stale = await service.get_course_map(owner, course_id)
        assert stale.status == "stale"
        assert stale.reason_code == REASON_SOURCE_CHANGED
        assert stale.point_count == 0
        assert stale.points == ()
    finally:
        await database.dispose()


class _RacingRepository(SemanticMapRepository):
    """Advance the source generation between building points and publishing them."""

    def __init__(self, database: Database) -> None:
        super().__init__(database)
        self.raced = False

    async def create_building_version(  # type: ignore[override]
        self,
        principal: Any,
        snapshot: Any,
        **kwargs: Any,
    ) -> Any:
        version = await super().create_building_version(principal, snapshot, **kwargs)
        async with self._database.session(principal) as session:
            await advance_source_generation(
                session,
                user_id=snapshot.user_id,
                course_id=snapshot.course_id,
            )
        self.raced = True
        return version


async def test_publish_rejects_candidate_when_source_changed(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-owner")
    course_id, model, _ = await _seed_course(database, owner)
    repository = _RacingRepository(database)
    service = SemanticMapService(repository)
    try:
        with pytest.raises(SemanticMapSourceChanged):
            await service.build_course_map(owner, course_id, model=model)
        assert repository.raced

        semantic_map = await service.get_course_map(owner, course_id)
        assert semantic_map.status == "stale"
        assert semantic_map.points == ()
    finally:
        await database.dispose()


async def test_build_fails_closed_for_empty_source(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-empty-owner")
    service = SemanticMapService(SemanticMapRepository(database))
    try:
        course_id, model, _ = await _seed_course(database, owner, vector_count=0)
        with pytest.raises(SemanticMapBuildUnavailable) as empty:
            await service.build_course_map(owner, course_id, model=model)
        assert str(empty.value) == REASON_NO_ACTIVE_EMBEDDINGS
    finally:
        await database.dispose()


async def test_build_fails_closed_for_incomplete_source(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-partial-owner")
    service = SemanticMapService(SemanticMapRepository(database))
    try:
        course_id, model, _ = await _seed_course(database, owner, vector_count=2)
        with pytest.raises(SemanticMapBuildUnavailable) as partial:
            await service.build_course_map(owner, course_id, model=model)
        assert str(partial.value) == REASON_INCOMPLETE_EMBEDDINGS
    finally:
        await database.dispose()
