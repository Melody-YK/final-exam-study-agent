from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from services.api.tests.integration.retrieval_helpers import seed_document_revision
from study_agent.config import AppMode, Settings
from study_agent.identity.principal import AuthenticationMethod, Principal
from study_agent.infrastructure.db.migrations import upgrade_database
from study_agent.infrastructure.db.session import Database
from study_agent.main import create_app
from study_agent.modules.courses.repository import CourseRepository
from study_agent.providers.factory import ProviderRegistry
from study_agent.providers.protocols import (
    EvidencePrompt,
    JsonCompletionPrompt,
    StructuredAnswerDraft,
    StructuredJsonDraft,
)
from study_agent.storage.local import LocalStorage


class StaticPrincipalProvider:
    def __init__(self, principal: Principal) -> None:
        self._principal = principal

    def resolve(self, client_host: str) -> Principal:
        del client_host
        return self._principal


def _settings(
    database_url: str,
    root: Path,
    *,
    generation_enabled: bool = False,
) -> Settings:
    return Settings(
        _env_file=None,
        app_mode=AppMode.TEST,
        database_url=SecretStr(database_url),
        local_storage_root=root,
        lexical_index_root=root / "lexical",
        course_terms=("流水线",),
        knowledge_dictionary_generation_enabled=generation_enabled,
    )


class FakeChatProvider:
    async def answer(self, request: EvidencePrompt) -> StructuredAnswerDraft:
        del request
        raise AssertionError("unexpected answer request")

    async def complete_json(self, request: JsonCompletionPrompt) -> StructuredJsonDraft:
        del request
        raise AssertionError("generation is performed by the runner, not the API")


def _providers(chat_provider: object | None = None) -> ProviderRegistry:
    return ProviderRegistry(
        embedding_provider=None,
        chat_provider=chat_provider,  # type: ignore[arg-type]
        http_client=None,
        owns_http_client=False,
    )


async def _seed_course(database: Database, principal: Principal) -> str:
    course = await CourseRepository(database).create(principal, "计算机系统结构")
    async with database.session(principal) as session:
        await seed_document_revision(
            session,
            user_id=course.user_id,
            course_id=course.id,
            text_chunks=("流水线 流水线 提高吞吐率",),
            active=True,
            preview=False,
        )
    return course.id


@pytest.mark.integration
async def test_dictionary_read_and_disabled_generation_boundaries(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="dictionary-api-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course_id = await _seed_course(database, principal)
    app = create_app(
        settings=_settings(test_database_url, tmp_path),
        database=database,
        storage=LocalStorage(tmp_path),
        principal_provider=StaticPrincipalProvider(principal),
        provider_registry=_providers(),
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            missing = await client.get(
                f"/api/v1/courses/{course_id}/knowledge-dictionary/entries/concept%3Amissing"
            )
            assert missing.status_code == 404
            assert missing.json()["code"] == "KNOWLEDGE_DICTIONARY_ENTRY_NOT_GENERATED"

            latest = await client.get(
                f"/api/v1/courses/{course_id}/knowledge-dictionary/jobs/latest"
            )
            assert latest.status_code == 200
            assert latest.json() is None

            disabled = await client.post(
                f"/api/v1/courses/{course_id}/knowledge-dictionary/jobs",
                json={"concept_keys": []},
            )
            assert disabled.status_code == 403
            assert disabled.json()["code"] == "KNOWLEDGE_DICTIONARY_GENERATION_DISABLED"
    finally:
        await database.dispose()


@pytest.mark.integration
async def test_dictionary_job_request_returns_a_run_enabled_status(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="dictionary-api-queue-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course_id = await _seed_course(database, principal)
    app = create_app(
        settings=_settings(test_database_url, tmp_path, generation_enabled=True),
        database=database,
        storage=LocalStorage(tmp_path),
        principal_provider=StaticPrincipalProvider(principal),
        provider_registry=_providers(FakeChatProvider()),
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            response = await client.post(
                f"/api/v1/courses/{course_id}/knowledge-dictionary/jobs",
                json={"concept_keys": []},
            )
            assert response.status_code == 202
            body = response.json()
            assert body["status"] == "pending"
            assert body["runner_enabled"] is False
            assert body["requested_count"] >= 1
            latest = await client.get(
                f"/api/v1/courses/{course_id}/knowledge-dictionary/jobs/latest"
            )
            assert latest.status_code == 200
            assert latest.json()["id"] == body["id"]
    finally:
        await database.dispose()


@pytest.mark.integration
async def test_dictionary_generation_requires_a_json_provider(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="dictionary-api-provider-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course_id = await _seed_course(database, principal)
    app = create_app(
        settings=_settings(test_database_url, tmp_path, generation_enabled=True),
        database=database,
        storage=LocalStorage(tmp_path),
        principal_provider=StaticPrincipalProvider(principal),
        provider_registry=_providers(),
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            response = await client.post(
                f"/api/v1/courses/{course_id}/knowledge-dictionary/jobs",
                json={"concept_keys": []},
            )
            assert response.status_code == 503
            assert response.json()["code"] == "PROVIDER_NOT_CONFIGURED"
    finally:
        await database.dispose()
