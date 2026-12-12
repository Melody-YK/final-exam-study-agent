"""HTTP contract coverage for note-batch create, poll, regeneration, and SSE.

These tests follow the repository's note-batch demo fixture style: a real
local PostgreSQL test database, seeded revisions, and an ASGI client with no
provider registry, so no external provider or network is ever contacted.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete
from starlette.requests import Request

from services.api.tests.integration.retrieval_helpers import seed_document_revision
from study_agent.config import AppMode, Settings
from study_agent.identity.principal import AuthenticationMethod, Principal
from study_agent.infrastructure.db.migrations import upgrade_database
from study_agent.infrastructure.db.models import (
    DocumentModel,
    NoteContentVersionModel,
    NoteGenerationOutputModel,
)
from study_agent.infrastructure.db.session import Database
from study_agent.main import create_app
from study_agent.modules.courses.repository import CourseRepository
from study_agent.modules.jobs.clock import SystemClock
from study_agent.modules.jobs.waiter import ClaimWaiter
from study_agent.modules.notes.demo_runner import DemoNoteRunner
from study_agent.providers.factory import ProviderRegistry
from study_agent.providers.protocols import Clock
from study_agent.storage.local import LocalStorage


class StaticPrincipalProvider:
    def __init__(self, principal: Principal) -> None:
        self._principal = principal

    def resolve(self, client_host: str) -> Principal:
        del client_host
        return self._principal


class _NoopNoteRunner:
    """Placeholder so POST scheduling never races a background task."""

    def schedule(self, batch_id: str) -> None:
        del batch_id


class _AdvancingClock:
    """Deterministic clock that can jump forward to expire event history."""

    def __init__(self, start: datetime) -> None:
        self._value = start

    def now(self) -> datetime:
        return self._value

    def advance(self, delta: timedelta) -> None:
        self._value += delta


class _RunThenExpireWaiter:
    """Complete the batch and expire its events during the first stream poll."""

    def __init__(self, clock: _AdvancingClock, runner: DemoNoteRunner) -> None:
        self._clock = clock
        self._runner = runner
        self._batch_id: str | None = None
        self._polls = 0

    async def wait(self, timeout_seconds: float) -> None:
        del timeout_seconds
        self._polls += 1
        if self._polls == 1:
            assert self._batch_id is not None
            await self._runner.run_once(self._batch_id)
            self._clock.advance(timedelta(hours=2))


def _settings(database_url: str, root: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "app_mode": AppMode.TEST,
        "database_url": SecretStr(database_url),
        "local_storage_root": root,
        "lexical_index_root": root / "lexical",
        "note_demo_phase_delay_seconds": 0,
    }
    values.update(overrides)
    return Settings(**values)


def _provider_registry_without_upstream() -> ProviderRegistry:
    return ProviderRegistry(
        embedding_provider=None,
        chat_provider=None,
        http_client=None,
        owns_http_client=False,
    )


async def _seed_ready_documents(
    database: Database,
    principal: Principal,
) -> tuple[str, tuple[str, str]]:
    course = await CourseRepository(database).create(principal, "笔记批次 HTTP 测试")
    document_ids: list[str] = []
    async with database.session(principal) as session:
        for text in (
            "进程是操作系统进行资源分配的基本单位。",
            "临界区需要互斥访问共享资源。",
        ):
            seeded = await seed_document_revision(
                session,
                user_id=course.user_id,
                course_id=course.id,
                text_chunks=[text],
                active=True,
                preview=False,
            )
            document = await session.get(DocumentModel, seeded.document_id)
            assert document is not None
            document.filename = f"chapter-{len(document_ids) + 1}.pdf"
            document_ids.append(document.id)
    return course.id, (document_ids[0], document_ids[1])


async def _build_app(
    test_database_url: str,
    tmp_path: Path,
    principal: Principal,
    *,
    settings_overrides: dict[str, object] | None = None,
    clock: Clock | None = None,
    claim_waiter: ClaimWaiter | None = None,
) -> tuple[FastAPI, Database, Settings]:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    settings = _settings(test_database_url, tmp_path, **(settings_overrides or {}))
    app = create_app(
        settings=settings,
        database=database,
        storage=LocalStorage(tmp_path),
        principal_provider=StaticPrincipalProvider(principal),
        provider_registry=_provider_registry_without_upstream(),
        clock=clock,
        claim_waiter=claim_waiter,
        note_runner=_NoopNoteRunner(),
    )
    return app, database, settings


# ---------------------------------------------------------------------------
# Create, poll, and idempotent retry
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_note_batch_create_poll_and_idempotent_retry(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    principal = Principal(
        subject="note-batch-poll",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    app, database, settings = await _build_app(test_database_url, tmp_path, principal)
    course_id, document_ids = await _seed_ready_documents(database, principal)
    payload = {
        "mode": "merged",
        "document_ids": list(document_ids),
        "title": "操作系统来源摘录",
    }
    runner = DemoNoteRunner(database, settings, SystemClock(), phase_delay_seconds=0)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            created = await client.post(
                f"/api/v1/courses/{course_id}/note-batches",
                headers={"Idempotency-Key": "poll-batch"},
                json=payload,
            )
            assert created.status_code == 202
            created_body = created.json()
            batch_id = created_body["id"]
            assert created.headers["location"] == f"/api/v1/note-batches/{batch_id}"
            assert created_body["status"] == "queued"
            assert created_body["command_kind"] == "create"
            assert created_body["mode"] == "merged"
            assert created_body["total_items"] == 1
            assert created_body["last_event_sequence"] == 1

            queued = await client.get(f"/api/v1/note-batches/{batch_id}")
            assert queued.status_code == 200
            assert queued.json()["status"] == "queued"

            assert await runner.run_once(batch_id) == batch_id

            completed = await client.get(f"/api/v1/note-batches/{batch_id}")
            assert completed.status_code == 200
            completed_body = completed.json()
            assert completed_body["status"] == "succeeded"
            assert completed_body["completed_items"] == 1
            assert completed_body["completed_at"] is not None
            assert completed_body["items"][0]["status"] == "succeeded"
            assert completed_body["items"][0]["note_id"]

            replay = await client.post(
                f"/api/v1/courses/{course_id}/note-batches",
                headers={"Idempotency-Key": "poll-batch"},
                json=payload,
            )
            assert replay.status_code == 202
            assert replay.json()["id"] == batch_id

            conflict = await client.post(
                f"/api/v1/courses/{course_id}/note-batches",
                headers={"Idempotency-Key": "poll-batch"},
                json={**payload, "title": "不同请求"},
            )
            assert conflict.status_code == 409
            assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    finally:
        await runner.shutdown()
        await database.dispose()


@pytest.mark.integration
async def test_note_batch_ownership_and_not_found(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    owner = Principal(
        subject="note-batch-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    outsider = Principal(
        subject="note-batch-outsider",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    settings = _settings(test_database_url, tmp_path)
    course_id, document_ids = await _seed_ready_documents(database, owner)
    owner_app = create_app(
        settings=settings,
        database=database,
        storage=LocalStorage(tmp_path),
        principal_provider=StaticPrincipalProvider(owner),
        provider_registry=_provider_registry_without_upstream(),
        note_runner=_NoopNoteRunner(),
    )
    outsider_app = create_app(
        settings=settings,
        database=database,
        storage=LocalStorage(tmp_path),
        principal_provider=StaticPrincipalProvider(outsider),
        provider_registry=_provider_registry_without_upstream(),
        note_runner=_NoopNoteRunner(),
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=owner_app),
            base_url="http://testserver",
        ) as client:
            created = await client.post(
                f"/api/v1/courses/{course_id}/note-batches",
                headers={"Idempotency-Key": "ownership-batch"},
                json={"mode": "merged", "document_ids": list(document_ids)},
            )
            assert created.status_code == 202
            batch_id = created.json()["id"]

        async with AsyncClient(
            transport=ASGITransport(app=outsider_app),
            base_url="http://testserver",
        ) as client:
            hidden = await client.get(f"/api/v1/note-batches/{batch_id}")
            hidden_events = await client.get(f"/api/v1/note-batches/{batch_id}/events?once=true")
            hidden_course = await client.post(
                f"/api/v1/courses/{course_id}/note-batches",
                headers={"Idempotency-Key": "outsider-batch"},
                json={"mode": "merged", "document_ids": [document_ids[0]]},
            )
        for response in (hidden, hidden_events, hidden_course):
            assert response.status_code == 404
            assert response.json()["code"] == "RESOURCE_NOT_FOUND"

        async with AsyncClient(
            transport=ASGITransport(app=owner_app),
            base_url="http://testserver",
        ) as client:
            missing = await client.get("/api/v1/note-batches/does-not-exist")
        assert missing.status_code == 404
        assert missing.json()["code"] == "RESOURCE_NOT_FOUND"
    finally:
        await database.dispose()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("scenario", "expected_status", "expected_code"),
    (
        ("invalid_mode", 422, "INVALID_REQUEST"),
        ("course_not_found", 404, "RESOURCE_NOT_FOUND"),
        ("unsupported_media", 415, "UNSUPPORTED_MEDIA_TYPE"),
        ("document_not_ready", 409, "NOTE_DOCUMENT_NOT_READY"),
        ("request_limit", 422, "NOTE_REQUEST_LIMIT_EXCEEDED"),
        ("demo_unavailable", 503, "NOTE_WORKFLOW_DISABLED"),
    ),
)
async def test_note_batch_create_error_mapping(
    test_database_url: str,
    tmp_path: Path,
    scenario: str,
    expected_status: int,
    expected_code: str,
) -> None:
    principal = Principal(
        subject=f"note-batch-error-{scenario}",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    overrides: dict[str, object] = {}
    if scenario == "request_limit":
        overrides["note_batch_max_documents"] = 1
    if scenario == "demo_unavailable":
        overrides["demo_lab_enabled"] = False
    app, database, _ = await _build_app(
        test_database_url,
        tmp_path,
        principal,
        settings_overrides=overrides,
    )
    course_id, document_ids = await _seed_ready_documents(database, principal)

    if scenario == "unsupported_media":
        async with database.session(principal) as session:
            document = await session.get(DocumentModel, document_ids[1])
            assert document is not None
            document.media_type = "image/png"
            document.filename = "chapter-2.png"
    elif scenario == "document_not_ready":
        async with database.session(principal) as session:
            document = await session.get(DocumentModel, document_ids[0])
            assert document is not None
            document.review_status = "pending"

    payload: dict[str, object]
    if scenario == "invalid_mode":
        payload = {"mode": "per_document", "document_ids": [document_ids[0]]}
    elif scenario == "unsupported_media":
        payload = {"mode": "merged", "document_ids": [document_ids[1]]}
    else:
        payload = {"mode": "merged", "document_ids": list(document_ids)}
    target_course_id = "missing-course" if scenario == "course_not_found" else course_id

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            response = await client.post(
                f"/api/v1/courses/{target_course_id}/note-batches",
                headers={"Idempotency-Key": f"error-{scenario}"},
                json=payload,
            )
        assert response.status_code == expected_status
        problem = response.json()
        assert problem["code"] == expected_code
        assert problem["status"] == expected_status
        assert problem["title"]
        assert problem["trace_id"]
        assert problem["retryable"] is (expected_code == "NOTE_DOCUMENT_NOT_READY")
    finally:
        await database.dispose()


# ---------------------------------------------------------------------------
# Regeneration and If-Match preconditions
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_note_batch_regeneration_preconditions(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    principal = Principal(
        subject="note-batch-regeneration",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    app, database, settings = await _build_app(test_database_url, tmp_path, principal)
    course_id, document_ids = await _seed_ready_documents(database, principal)
    runner = DemoNoteRunner(database, settings, SystemClock(), phase_delay_seconds=0)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            created = await client.post(
                f"/api/v1/courses/{course_id}/note-batches",
                headers={"Idempotency-Key": "regeneration-source"},
                json={"mode": "merged", "document_ids": list(document_ids)},
            )
            assert created.status_code == 202
            batch_id = created.json()["id"]
            assert await runner.run_once(batch_id) == batch_id
            completed = await client.get(f"/api/v1/note-batches/{batch_id}")
            note_id = completed.json()["items"][0]["note_id"]
            assert note_id

            regenerated = await client.post(
                f"/api/v1/notes/{note_id}/regeneration-batches",
                headers={"Idempotency-Key": "regeneration-valid", "If-Match": '"1"'},
            )
            assert regenerated.status_code == 202
            regenerated_body = regenerated.json()
            assert (
                regenerated.headers["location"] == f"/api/v1/note-batches/{regenerated_body['id']}"
            )
            assert regenerated_body["command_kind"] == "regeneration"
            assert regenerated_body["target_note_id"] == note_id
            assert regenerated_body["target_note_version"] == 1

            replayed = await client.post(
                f"/api/v1/notes/{note_id}/regeneration-batches",
                headers={"Idempotency-Key": "regeneration-valid", "If-Match": '"1"'},
            )
            assert replayed.status_code == 202
            assert replayed.json()["id"] == regenerated_body["id"]

            same_key_new_version = await client.post(
                f"/api/v1/notes/{note_id}/regeneration-batches",
                headers={"Idempotency-Key": "regeneration-valid", "If-Match": '"2"'},
            )
            assert same_key_new_version.status_code == 409
            assert same_key_new_version.json()["code"] == "IDEMPOTENCY_CONFLICT"

            mismatched = await client.post(
                f"/api/v1/notes/{note_id}/regeneration-batches",
                headers={"Idempotency-Key": "regeneration-mismatch", "If-Match": '"2"'},
            )
            assert mismatched.status_code == 412
            assert mismatched.json()["code"] == "VERSION_CONFLICT"

            required = await client.post(
                f"/api/v1/notes/{note_id}/regeneration-batches",
                headers={"Idempotency-Key": "regeneration-required"},
            )
            assert required.status_code == 428
            assert required.json()["code"] == "PRECONDITION_REQUIRED"
    finally:
        await runner.shutdown()
        await database.dispose()


@pytest.mark.integration
@pytest.mark.parametrize("if_match", ["abc", "0", "-1", ""])
async def test_note_batch_regeneration_rejects_invalid_if_match(
    test_database_url: str,
    tmp_path: Path,
    if_match: str,
) -> None:
    principal = Principal(
        subject="note-batch-invalid-etag",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    app, database, _ = await _build_app(test_database_url, tmp_path, principal)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            response = await client.post(
                "/api/v1/notes/does-not-exist/regeneration-batches",
                headers={"Idempotency-Key": f"invalid-etag-{if_match}", "If-Match": if_match},
            )
        assert response.status_code == 422
        problem = response.json()
        assert problem["code"] == "INVALID_REQUEST"
        assert problem["status"] == 422
    finally:
        await database.dispose()


@pytest.mark.integration
async def test_note_batch_regeneration_missing_version_snapshot(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    principal = Principal(
        subject="note-batch-missing-version",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    app, database, settings = await _build_app(test_database_url, tmp_path, principal)
    course_id, document_ids = await _seed_ready_documents(database, principal)
    runner = DemoNoteRunner(database, settings, SystemClock(), phase_delay_seconds=0)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            created = await client.post(
                f"/api/v1/courses/{course_id}/note-batches",
                headers={"Idempotency-Key": "missing-version-source"},
                json={"mode": "merged", "document_ids": [document_ids[0]]},
            )
            batch_id = created.json()["id"]
            assert await runner.run_once(batch_id) == batch_id
            completed = await client.get(f"/api/v1/note-batches/{batch_id}")
            note_id = completed.json()["items"][0]["note_id"]
            assert note_id

        async with database.session(principal) as session:
            await session.execute(
                delete(NoteGenerationOutputModel).where(
                    NoteGenerationOutputModel.note_id == note_id
                )
            )
            await session.execute(
                delete(NoteContentVersionModel).where(NoteContentVersionModel.note_id == note_id)
            )

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            response = await client.post(
                f"/api/v1/notes/{note_id}/regeneration-batches",
                headers={"Idempotency-Key": "missing-version", "If-Match": '"1"'},
            )
        assert response.status_code == 409
        assert response.json()["code"] == "NOTE_VERSION_NOT_FOUND"
    finally:
        await runner.shutdown()
        await database.dispose()


# ---------------------------------------------------------------------------
# Event streams
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize("outcome", ["succeeded", "failed", "empty"])
async def test_note_batch_event_streams(
    test_database_url: str,
    tmp_path: Path,
    outcome: str,
) -> None:
    principal = Principal(
        subject=f"note-batch-events-{outcome}",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    app, database, settings = await _build_app(test_database_url, tmp_path, principal)
    course_id, document_ids = await _seed_ready_documents(database, principal)
    runner = DemoNoteRunner(database, settings, SystemClock(), phase_delay_seconds=0)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            created = await client.post(
                f"/api/v1/courses/{course_id}/note-batches",
                headers={"Idempotency-Key": f"events-{outcome}"},
                json={"mode": "merged", "document_ids": [document_ids[0]]},
            )
            assert created.status_code == 202
            batch_id = created.json()["id"]

            if outcome == "failed":
                async with database.session(principal) as session:
                    document = await session.get(DocumentModel, document_ids[0])
                    assert document is not None
                    document.deletion_epoch += 1
            if outcome != "empty":
                assert await runner.run_once(batch_id) == batch_id

            if outcome == "empty":
                response = await client.get(
                    f"/api/v1/note-batches/{batch_id}/events?once=true",
                    headers={"Last-Event-ID": "999"},
                )
                assert response.status_code == 200
                assert ": heartbeat" in response.text
                assert "event:" not in response.text
            else:
                response = await client.get(f"/api/v1/note-batches/{batch_id}/events?once=true")
                assert response.status_code == 200
                assert response.headers["content-type"].startswith("text/event-stream")
                expected_event = (
                    "note.batch.succeeded" if outcome == "succeeded" else "note.batch.failed"
                )
                assert f"event: {expected_event}" in response.text
                assert "id: 1" in response.text
                data_lines = [
                    line.removeprefix("data: ")
                    for line in response.text.splitlines()
                    if line.startswith("data: ")
                ]
                assert data_lines
                for line in data_lines:
                    envelope = json.loads(line)
                    assert envelope["sequence"] >= 1
                    assert envelope["event_type"]
    finally:
        await runner.shutdown()
        await database.dispose()


@pytest.mark.integration
async def test_note_batch_event_stream_disconnect_terminates(
    test_database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    principal = Principal(
        subject="note-batch-events-disconnect",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    app, database, settings = await _build_app(test_database_url, tmp_path, principal)
    course_id, document_ids = await _seed_ready_documents(database, principal)
    runner = DemoNoteRunner(database, settings, SystemClock(), phase_delay_seconds=0)

    async def always_disconnected(self: Request) -> bool:
        del self
        return True

    monkeypatch.setattr(Request, "is_disconnected", always_disconnected)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            created = await client.post(
                f"/api/v1/courses/{course_id}/note-batches",
                headers={"Idempotency-Key": "events-disconnect"},
                json={"mode": "merged", "document_ids": [document_ids[0]]},
            )
            batch_id = created.json()["id"]
            assert await runner.run_once(batch_id) == batch_id

            response = await client.get(f"/api/v1/note-batches/{batch_id}/events")
        assert response.status_code == 200
        assert "event: note.batch.succeeded" in response.text
        assert ": heartbeat" in response.text
        assert response.text.count(": heartbeat") == 1
    finally:
        await runner.shutdown()
        await database.dispose()


@pytest.mark.integration
async def test_note_batch_event_stream_resets_when_history_expires(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    principal = Principal(
        subject="note-batch-events-reset",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    settings = _settings(
        test_database_url,
        tmp_path,
        sse_heartbeat_seconds=1,
        note_event_retention_seconds=60,
        note_command_dedup_retention_seconds=60,
    )
    clock = _AdvancingClock(datetime(2026, 8, 19, 12, 0, tzinfo=UTC))
    runner = DemoNoteRunner(database, settings, clock, phase_delay_seconds=0)
    waiter = _RunThenExpireWaiter(clock, runner)
    app = create_app(
        settings=settings,
        database=database,
        storage=LocalStorage(tmp_path),
        principal_provider=StaticPrincipalProvider(principal),
        provider_registry=_provider_registry_without_upstream(),
        clock=clock,
        claim_waiter=waiter,
        note_runner=_NoopNoteRunner(),
    )
    course_id, document_ids = await _seed_ready_documents(database, principal)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            created = await client.post(
                f"/api/v1/courses/{course_id}/note-batches",
                headers={"Idempotency-Key": "events-reset"},
                json={"mode": "merged", "document_ids": [document_ids[0]]},
            )
            assert created.status_code == 202
            batch_id = created.json()["id"]
            waiter._batch_id = batch_id

            response = await client.get(f"/api/v1/note-batches/{batch_id}/events")
        assert response.status_code == 200
        assert "event: note.batch.created" in response.text
        assert "event: stream.reset" in response.text
        assert "EVENT_HISTORY_EXPIRED" in response.text
        assert ": heartbeat" in response.text
    finally:
        await runner.shutdown()
        await database.dispose()


@pytest.mark.integration
@pytest.mark.parametrize("last_event_id", ["abc", "-1"])
async def test_note_batch_event_stream_rejects_invalid_last_event_id(
    test_database_url: str,
    tmp_path: Path,
    last_event_id: str,
) -> None:
    principal = Principal(
        subject=f"note-batch-events-cursor-{last_event_id}",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    app, database, _ = await _build_app(test_database_url, tmp_path, principal)
    course_id, document_ids = await _seed_ready_documents(database, principal)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            created = await client.post(
                f"/api/v1/courses/{course_id}/note-batches",
                headers={"Idempotency-Key": f"events-cursor-{last_event_id}"},
                json={"mode": "merged", "document_ids": [document_ids[0]]},
            )
            batch_id = created.json()["id"]
            response = await client.get(
                f"/api/v1/note-batches/{batch_id}/events?once=true",
                headers={"Last-Event-ID": last_event_id},
            )
        assert response.status_code == 422
        problem = response.json()
        assert problem["code"] == "INVALID_REQUEST"
        assert problem["status"] == 422
    finally:
        await database.dispose()
