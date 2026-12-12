from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select, update

from services.api.tests.integration.test_semantic_map import _principal, _seed_course
from study_agent.config import AppMode, Settings
from study_agent.identity.principal import AuthenticationMethod, LocalPrincipalProvider, Principal
from study_agent.infrastructure.db.migrations import upgrade_database
from study_agent.infrastructure.db.models import SemanticMapJobModel, UserModel
from study_agent.infrastructure.db.session import Database
from study_agent.main import create_app
from study_agent.modules.semantic_map.jobs import (
    ACTION_INVALIDATE_ONLY,
    ACTION_REBUILD,
    JOB_FAILED,
    JOB_STALE,
    JOB_SUCCEEDED,
    SemanticMapJobRepository,
    SemanticMapJobRunner,
    enqueue_map_job,
    register_source_change,
)
from study_agent.modules.semantic_map.repository import SemanticMapRepository
from study_agent.modules.semantic_map.service import SemanticMapService
from study_agent.modules.semantic_map.state import advance_source_generation

pytestmark = pytest.mark.integration


def _user_principal(subject: str) -> Principal:
    return Principal(subject=subject, authentication_method=AuthenticationMethod.LOCAL)


async def _user_id(database: Database, principal: Principal) -> str:
    async with database.session(principal) as session:
        value = await session.scalar(
            select(UserModel.id).where(UserModel.subject == principal.subject)
        )
    assert value is not None
    return value


async def _jobs_for(database: Database, principal: Principal, course_id: str) -> list[str]:
    async with database.session(principal) as session:
        rows = await session.scalars(
            select(SemanticMapJobModel)
            .where(SemanticMapJobModel.course_id == course_id)
            .order_by(SemanticMapJobModel.created_at, SemanticMapJobModel.id)
        )
        return [row.status for row in rows]


async def test_source_change_coalesces_to_newest_generation(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-jobs-owner")
    course_id, _, _ = await _seed_course(database, owner)
    try:
        user_id = await _user_id(database, owner)
        async with database.session(owner) as session:
            first = await register_source_change(session, user_id=user_id, course_id=course_id)
        async with database.session(owner) as session:
            second = await register_source_change(session, user_id=user_id, course_id=course_id)

        assert (first, second) == (1, 2)
        statuses = await _jobs_for(database, owner, course_id)
        assert statuses == [JOB_STALE, "pending"]

        async with database.session(owner) as session:
            pending = await session.scalar(
                select(SemanticMapJobModel).where(
                    SemanticMapJobModel.course_id == course_id,
                    SemanticMapJobModel.status == "pending",
                )
            )
        assert pending is not None
        assert pending.requested_source_generation == 2
        assert pending.action == ACTION_REBUILD
    finally:
        await database.dispose()


async def test_runner_publishes_a_map_for_an_enqueued_generation(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-runner-owner")
    course_id, model, chunk_ids = await _seed_course(database, owner)
    try:
        user_id = await _user_id(database, owner)
        await SemanticMapRepository(database).ensure_source_generation(owner, course_id)
        async with database.session(owner) as session:
            job = await enqueue_map_job(session, user_id=user_id, course_id=course_id, generation=1)
        assert job.action == ACTION_REBUILD

        runner = SemanticMapJobRunner(database, runner_id="semantic-map-test-runner")
        assert await runner.run_once() == JOB_SUCCEEDED

        semantic_map = await SemanticMapService(SemanticMapRepository(database)).get_course_map(
            owner, course_id
        )
        assert semantic_map.status == "ready"
        assert semantic_map.point_count == 3
        assert {point.chunk_id for point in semantic_map.points} == set(chunk_ids)

        async with database.session(owner) as session:
            stored = await session.scalar(
                select(SemanticMapJobModel).where(SemanticMapJobModel.id == job.id)
            )
        assert stored is not None
        assert stored.status == JOB_SUCCEEDED
        assert stored.map_version_id == semantic_map.version_id
        assert stored.lease_owner_id is None
        assert stored.attempt_count == 1
        del model
    finally:
        await database.dispose()


async def test_runner_marks_job_stale_when_generation_advanced(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-stale-owner")
    course_id, _, _ = await _seed_course(database, owner)
    try:
        user_id = await _user_id(database, owner)
        await SemanticMapRepository(database).ensure_source_generation(owner, course_id)
        async with database.session(owner) as session:
            job = await enqueue_map_job(session, user_id=user_id, course_id=course_id, generation=1)
        # The source moved on without a replacement request: the claim must refuse
        # to publish a projection of a superseded generation.
        async with database.session(owner) as session:
            await advance_source_generation(session, user_id=user_id, course_id=course_id)

        runner = SemanticMapJobRunner(database, runner_id="semantic-map-stale-runner")
        assert await runner.run_once() is None

        async with database.session(owner) as session:
            stored = await session.scalar(
                select(SemanticMapJobModel).where(SemanticMapJobModel.id == job.id)
            )
        assert stored is not None
        assert stored.status == JOB_STALE
        assert stored.failure_code == "SOURCE_CHANGED"

        semantic_map = await SemanticMapService(SemanticMapRepository(database)).get_course_map(
            owner, course_id
        )
        # Nothing was ever published for this course, so the read stays empty
        # rather than exposing a projection of a superseded generation.
        assert semantic_map.status == "not_ready"
        assert semantic_map.points == ()
    finally:
        await database.dispose()


async def test_lost_lease_cannot_finish_a_job(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-lease-owner")
    course_id, _, _ = await _seed_course(database, owner)
    try:
        user_id = await _user_id(database, owner)
        await SemanticMapRepository(database).ensure_source_generation(owner, course_id)
        async with database.session(owner) as session:
            await enqueue_map_job(session, user_id=user_id, course_id=course_id, generation=1)

        jobs = SemanticMapJobRepository(database, runner_id="semantic-map-lease-runner")
        work = await jobs.claim()
        assert work is not None

        # Another runner takes the job over while the first attempt is still running.
        async with database.session(owner) as session:
            await session.execute(
                update(SemanticMapJobModel)
                .where(SemanticMapJobModel.id == work.job_id)
                .values(lease_version=SemanticMapJobModel.lease_version + 1)
            )
        assert await jobs.mark_succeeded(work, map_version_id=None) is False
        assert await jobs.heartbeat(work) is False

        async with database.session(owner) as session:
            stored = await session.scalar(
                select(SemanticMapJobModel).where(SemanticMapJobModel.id == work.job_id)
            )
        assert stored is not None
        assert stored.status == "running"
    finally:
        await database.dispose()


async def test_source_change_without_embeddings_records_invalidate_only(
    test_database_url: str,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("semantic-map-invalidate-owner")
    course_id, _, _ = await _seed_course(database, owner, vector_count=0)
    try:
        user_id = await _user_id(database, owner)
        async with database.session(owner) as session:
            await register_source_change(session, user_id=user_id, course_id=course_id)
        async with database.session(owner) as session:
            job = await session.scalar(
                select(SemanticMapJobModel).where(SemanticMapJobModel.course_id == course_id)
            )
        assert job is not None
        assert job.action == ACTION_INVALIDATE_ONLY
        assert job.status == JOB_FAILED
        assert job.failure_code == "NO_EMBEDDING_MODEL"

        runner = SemanticMapJobRunner(database, runner_id="semantic-map-invalidate-runner")
        assert await runner.run_once() is None
        assert await runner.any_active_jobs() is False
    finally:
        await database.dispose()


def _settings(database_url: str, root: Path) -> Settings:
    return Settings(
        app_mode=AppMode.TEST,
        database_url=SecretStr(database_url),
        local_storage_root=root,
        lexical_index_root=root / "lexical",
    )


async def test_rebuild_endpoint_enqueues_and_get_reports_build_status(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("local-user")
    course_id, _, _ = await _seed_course(database, owner)
    app = create_app(
        settings=_settings(test_database_url, tmp_path),
        database=database,
        storage=None,
        principal_provider=LocalPrincipalProvider(),
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            first = await client.post(f"/api/v1/courses/{course_id}/semantic-map/rebuild")
            second = await client.post(f"/api/v1/courses/{course_id}/semantic-map/rebuild")
            fetched = await client.get(f"/api/v1/courses/{course_id}/semantic-map")
            missing = await client.post("/api/v1/courses/not-visible/semantic-map/rebuild")

        assert first.status_code == 202
        assert first.json()["status"] == "pending"
        assert first.json()["action"] == "rebuild"
        # Repeated requests must not create parallel builds.
        assert second.status_code == 202
        assert (
            second.json()["requested_source_generation"]
            == first.json()["requested_source_generation"]
        )

        assert fetched.status_code == 200
        body = fetched.json()
        assert body["status"] == "not_ready"
        assert body["reason_code"] == "SEMANTIC_MAP_NOT_BUILT"
        assert body["build"]["status"] == "pending"
        assert "points" in body and body["points"] == []

        assert missing.status_code == 404
    finally:
        await database.dispose()


async def test_rebuild_endpoint_requires_initialized_source_state(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    """An explicit user rebuild is the sanctioned backfill trigger, not a 409."""

    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = Principal(
        subject="local-user",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course_id = str(uuid4())
    try:
        async with database.session(owner) as session:
            from study_agent.infrastructure.db.models import CourseModel

            user_id = await session.scalar(
                select(UserModel.id).where(UserModel.subject == owner.subject)
            )
            if user_id is None:
                user = UserModel(
                    id=str(uuid4()),
                    subject=owner.subject,
                    authentication_method=owner.authentication_method.value,
                )
                session.add(user)
                await session.flush()
                user_id = user.id
            session.add(
                CourseModel(
                    id=course_id,
                    user_id=user_id,
                    title="No source state",
                    lifecycle="active",
                    row_version=1,
                )
            )
        app = create_app(
            settings=_settings(test_database_url, tmp_path),
            database=database,
            storage=None,
            principal_provider=LocalPrincipalProvider(),
        )
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            response = await client.post(f"/api/v1/courses/{course_id}/semantic-map/rebuild")
            fetched = await client.get(f"/api/v1/courses/{course_id}/semantic-map")

        assert response.status_code == 202
        assert response.json()["requested_source_generation"] == 1
        # No active chunks, so there is nothing to rebuild yet: recorded honestly.
        assert response.json()["action"] == "invalidate_only"
        assert response.json()["failure_code"] == "NO_EMBEDDING_MODEL"
        assert fetched.json()["status"] == "not_ready"
        assert fetched.json()["reason_code"] == "SEMANTIC_MAP_NOT_BUILT"
        assert fetched.json()["build"]["status"] == "failed"
    finally:
        await database.dispose()
