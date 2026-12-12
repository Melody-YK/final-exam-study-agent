from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import func, select, update

from services.api.tests.integration.retrieval_helpers import seed_document_revision
from study_agent.config import AppMode, Settings
from study_agent.identity.principal import AuthenticationMethod, Principal
from study_agent.infrastructure.db.migrations import upgrade_database
from study_agent.infrastructure.db.models import (
    DocumentModel,
    KnowledgeDictionaryEntryModel,
    KnowledgeDictionaryJobModel,
    RevisionChunkModel,
)
from study_agent.infrastructure.db.session import Database
from study_agent.modules.courses.repository import CourseRepository
from study_agent.modules.knowledge_dictionary.jobs import (
    JOB_SUCCEEDED,
    KnowledgeDictionaryJobRepository,
    KnowledgeDictionaryJobRunner,
    graph_source_fingerprint,
)
from study_agent.modules.knowledge_dictionary.service import KnowledgeDictionaryService
from study_agent.modules.knowledge_graph import KnowledgeGraphService
from study_agent.modules.retrieval.tokenizer import ChineseTokenizer
from study_agent.providers.factory import ProviderRegistry
from study_agent.providers.protocols import (
    EvidencePrompt,
    JsonCompletionPrompt,
    StructuredAnswerDraft,
    StructuredJsonDraft,
)


class FakeChatProvider:
    def __init__(self) -> None:
        self.requests: list[JsonCompletionPrompt] = []

    async def answer(self, request: EvidencePrompt) -> StructuredAnswerDraft:
        del request
        raise AssertionError("dictionary generation must not call answer")

    async def complete_json(self, request: JsonCompletionPrompt) -> StructuredJsonDraft:
        self.requests.append(request)
        sources = request.payload["sources"]
        assert isinstance(sources, list) and sources
        first_handle = sources[0]["source_id"]
        return StructuredJsonDraft(
            payload={
                "aliases": [{"text": "指令重叠执行", "sources": [first_handle]}],
                "definition": {
                    "text": "流水线让多条指令在时间上重叠执行。",
                    "sources": [first_handle],
                },
                "constraints": [
                    {
                        "kind": "calculation",
                        "text": "实际性能计算必须计入停顿。",
                        "sources": [first_handle],
                    }
                ],
            },
            model="cheap-test-model",
            usage={"input_tokens": 100, "output_tokens": 40},
        )


def _settings(database_url: str, root: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_mode=AppMode.TEST,
        database_url=SecretStr(database_url),
        local_storage_root=root,
        lexical_index_root=root / "lexical",
        course_terms=("流水线",),
        chat_provider="deepseek",
        chat_model="cheap-test-model",
        knowledge_dictionary_generation_enabled=True,
        knowledge_dictionary_runner_enabled=True,
        knowledge_dictionary_max_evidence_chunks=3,
        knowledge_dictionary_max_evidence_chars=2000,
    )


@pytest.mark.integration
async def test_dictionary_runner_generates_a_cited_active_entry(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="dictionary-runner-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course = await CourseRepository(database).create(principal, "计算机系统结构")
    async with database.session(principal) as session:
        await seed_document_revision(
            session,
            user_id=course.user_id,
            course_id=course.id,
            text_chunks=("流水线 让多条指令重叠执行 流水线 提高吞吐率",),
            active=True,
            preview=False,
        )
    settings = _settings(test_database_url, tmp_path)
    graph_service = KnowledgeGraphService(database, ChineseTokenizer(("流水线",)))
    provider = FakeChatProvider()
    registry = ProviderRegistry(
        embedding_provider=None,
        chat_provider=provider,
        http_client=None,
        owns_http_client=False,
    )
    runner = KnowledgeDictionaryJobRunner(
        database,
        settings,
        provider_registry=registry,
        runner_id="dictionary-test-runner",
    )
    jobs = KnowledgeDictionaryJobRepository(
        database,
        runner_id="dictionary-test-owner",
        lease_seconds=60,
        max_attempts=2,
    )
    dictionary = KnowledgeDictionaryService(database)
    try:
        graph = await graph_service.get_course_graph(
            principal, course.id, node_limit=10, edge_limit=20
        )
        concept = next(node for node in graph.nodes if node.label == "流水线")
        job = await jobs.request(
            principal,
            course.id,
            concept_keys=(concept.id,),
            max_concepts=10,
            source_fingerprint=graph_source_fingerprint(graph),
        )
        assert await runner.run_once() == JOB_SUCCEEDED
        latest = await jobs.latest_for_course(principal, course.id)
        assert latest is not None
        assert latest.id == job.id
        assert latest.status == JOB_SUCCEEDED
        assert latest.completed_concept_keys == [concept.id]
        assert latest.failed_concepts == []

        entry = await dictionary.get_entry(principal, course.id, concept.id)
        assert entry.version == 1
        assert entry.status == "active"
        assert entry.provider_model == "cheap-test-model"
        assert entry.usage == {"input_tokens": 100, "output_tokens": 40}
        assert [claim.kind for claim in entry.claims] == ["alias", "definition", "constraint"]
        assert all(claim.evidence for claim in entry.claims)
        assert entry.claims[1].evidence[0].quote

        assert len(provider.requests) == 1
        prompt_sources = provider.requests[0].payload["sources"]
        assert isinstance(prompt_sources, list)
        assert "text" in prompt_sources[0]
    finally:
        await database.dispose()


@pytest.mark.integration
async def test_dictionary_job_claim_and_completion_are_single_writer_fenced(
    test_database_url: str,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="dictionary-job-fencing-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course = await CourseRepository(database).create(principal, "计算机系统结构")
    async with database.session(principal) as session:
        await seed_document_revision(
            session,
            user_id=course.user_id,
            course_id=course.id,
            text_chunks=("流水线 流水线 重叠执行",),
            active=True,
            preview=False,
        )
    graph = await KnowledgeGraphService(database, ChineseTokenizer(("流水线",))).get_course_graph(
        principal, course.id, node_limit=10, edge_limit=20
    )
    concept = next(node for node in graph.nodes if node.label == "流水线")
    writer = KnowledgeDictionaryJobRepository(
        database,
        runner_id="dictionary-writer-a",
        lease_seconds=60,
        max_attempts=2,
    )
    contender = KnowledgeDictionaryJobRepository(
        database,
        runner_id="dictionary-writer-b",
        lease_seconds=60,
        max_attempts=2,
    )
    try:
        await writer.request(
            principal,
            course.id,
            concept_keys=(concept.id,),
            max_concepts=10,
            source_fingerprint=graph_source_fingerprint(graph),
        )
        work = await writer.claim()
        assert work is not None
        assert work.completed_concept_keys == ()

        assert await contender.claim() is None
        assert await contender.heartbeat(work) is False
        assert (
            await contender.finish(
                work,
                status="succeeded",
                completed=(concept.id,),
                failed=(),
                failure_code=None,
            )
            is False
        )
        assert await writer.update_checkpoint(
            work,
            completed=(concept.id,),
            failed=(),
        )
        assert await writer.finish(
            work,
            status="succeeded",
            completed=(concept.id,),
            failed=(),
            failure_code=None,
        )
    finally:
        await database.dispose()


@pytest_asyncio.fixture
async def dictionary_case(test_database_url: str, tmp_path: Path) -> AsyncIterator[SimpleNamespace]:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject=f"dictionary-regression-{uuid4()}", authentication_method=AuthenticationMethod.LOCAL
    )
    course = await CourseRepository(database).create(principal, "回归课程")
    async with database.session(principal) as session:
        seeded = await seed_document_revision(
            session,
            user_id=course.user_id,
            course_id=course.id,
            text_chunks=("流水线 流水线 重叠执行; 吞吐率 吞吐率 衡量性能。",),
            active=True,
            preview=False,
        )
    settings = _settings(test_database_url, tmp_path)
    graph = await KnowledgeGraphService(
        database, ChineseTokenizer(settings.course_terms)
    ).get_course_graph(
        principal,
        course.id,
        node_limit=100,
        edge_limit=300,
    )
    keys = tuple(node.id for node in graph.nodes if node.kind.value == "concept")
    assert len(keys) >= 2
    jobs = KnowledgeDictionaryJobRepository(
        database, runner_id="regression-request", lease_seconds=5, max_attempts=1
    )
    case = SimpleNamespace(
        database=database,
        principal=principal,
        course=course,
        seeded=seeded,
        settings=settings,
        graph=graph,
        keys=keys,
        jobs=jobs,
    )
    try:
        yield case
    finally:
        await database.dispose()


async def _request_case_job(case: SimpleNamespace, *, keys: tuple[str, ...] | None = None):
    return await case.jobs.request(
        case.principal,
        case.course.id,
        concept_keys=keys or case.keys,
        max_concepts=100,
        source_fingerprint=graph_source_fingerprint(case.graph),
    )


def _case_runner(case: SimpleNamespace, provider: FakeChatProvider) -> KnowledgeDictionaryJobRunner:
    return KnowledgeDictionaryJobRunner(
        case.database,
        case.settings,
        provider_registry=ProviderRegistry(
            embedding_provider=None,
            chat_provider=provider,
            http_client=None,
            owns_http_client=False,
        ),
        runner_id="regression-runner",
        heartbeat_seconds=0.05,
    )


class HookedChatProvider(FakeChatProvider):
    def __init__(self, hook: Callable[[], Awaitable[None]]) -> None:
        super().__init__()
        self.hook = hook

    async def complete_json(self, request: JsonCompletionPrompt) -> StructuredJsonDraft:
        draft = await super().complete_json(request)
        await self.hook()
        return draft


@pytest.mark.integration
async def test_superseded_dictionary_runner_cannot_publish_or_continue(
    dictionary_case: SimpleNamespace,
) -> None:
    case = dictionary_case
    old = await _request_case_job(case)

    async def supersede() -> None:
        await _request_case_job(case)

    provider = HookedChatProvider(supersede)
    await _case_runner(case, provider).run_once()
    async with case.database.session(case.principal) as session:
        count = await session.scalar(
            select(func.count()).select_from(KnowledgeDictionaryEntryModel)
        )
    assert count == 0, "a superseded worker must not publish dictionary entries"
    assert len(provider.requests) == 1, "lost ownership must stop further paid calls"
    stored = await case.jobs.get_for_principal(case.principal, case.course.id, old.id)
    assert stored.status == "stale"
    assert stored.completed_concept_keys == []


@pytest.mark.integration
@pytest.mark.parametrize("change", ["revision", "deleted", "hash", "review"])
async def test_changed_source_never_replaces_active_dictionary_entry(
    dictionary_case: SimpleNamespace, change: str
) -> None:
    case = dictionary_case
    key = case.keys[0]
    await _request_case_job(case, keys=(key,))
    assert await _case_runner(case, FakeChatProvider()).run_once() == "succeeded"
    service = KnowledgeDictionaryService(case.database)
    original = await service.get_entry(case.principal, case.course.id, key)
    job = await _request_case_job(case, keys=(key,))

    async def change_source() -> None:
        async with case.database.session(case.principal) as session:
            if change == "revision":
                await seed_document_revision(
                    session,
                    user_id=case.course.user_id,
                    course_id=case.course.id,
                    document_id=case.seeded.document_id,
                    revision_ordinal=2,
                    text_chunks=("流水线 流水线 新内容",),
                    active=True,
                    preview=False,
                )
            elif change == "hash":
                await session.execute(
                    update(RevisionChunkModel)
                    .where(RevisionChunkModel.id.in_(case.seeded.chunk_ids))
                    .values(content_sha256="a" * 64)
                )
            else:
                values = (
                    {"deleted_at": datetime.now(UTC)}
                    if change == "deleted"
                    else {"review_status": "pending"}
                )
                await session.execute(
                    update(DocumentModel)
                    .where(DocumentModel.id == case.seeded.document_id)
                    .values(**values)
                )

    await _case_runner(case, HookedChatProvider(change_source)).run_once()
    current = await service.get_entry(case.principal, case.course.id, key)
    assert current.id == original.id, "stale generation must preserve the prior active version"
    stored = await case.jobs.get_for_principal(case.principal, case.course.id, job.id)
    assert stored.status == "stale"
    assert stored.completed_concept_keys == []


@pytest.mark.integration
async def test_expired_final_dictionary_attempt_becomes_terminal(
    dictionary_case: SimpleNamespace,
) -> None:
    case = dictionary_case
    job = await _request_case_job(case)
    work = await case.jobs.claim()
    assert work is not None and work.attempt == work.max_attempts == 1
    async with case.database.session(case.principal) as session:
        await session.execute(
            update(KnowledgeDictionaryJobModel)
            .where(KnowledgeDictionaryJobModel.id == job.id)
            .values(
                lease_expires_at=datetime.now(UTC) - timedelta(seconds=1),
                completed_concept_keys=[case.keys[0]],
            )
        )
    assert await case.jobs.claim() is None
    stored = await case.jobs.get_for_principal(case.principal, case.course.id, job.id)
    assert stored.status == "failed"
    assert stored.failure_code == "ATTEMPTS_EXHAUSTED"
    assert stored.completed_concept_keys == [case.keys[0]]
    assert stored.completed_at is not None
    assert stored.lease_owner_id is stored.lease_token_hash is stored.lease_expires_at is None
    assert await case.jobs.heartbeat(work) is False


@pytest.mark.integration
async def test_dictionary_runner_heartbeats_while_provider_is_waiting(
    dictionary_case: SimpleNamespace,
) -> None:
    case = dictionary_case
    job = await _request_case_job(case, keys=(case.keys[0],))
    entered, release = asyncio.Event(), asyncio.Event()

    async def wait_for_release() -> None:
        entered.set()
        await release.wait()

    runner = _case_runner(case, HookedChatProvider(wait_for_release))
    task = asyncio.create_task(runner.run_once())
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        before = await case.jobs.get_for_principal(case.principal, case.course.id, job.id)
        await asyncio.sleep(0.2)
        after = await case.jobs.get_for_principal(case.principal, case.course.id, job.id)
        assert after.heartbeat_at > before.heartbeat_at
        assert after.lease_expires_at > before.lease_expires_at
    finally:
        release.set()
        await task


@pytest.mark.integration
@pytest.mark.parametrize("fence_change", ["expiry", "owner", "version", "token"])
async def test_dictionary_publication_rejects_lost_lease(
    dictionary_case: SimpleNamespace, fence_change: str
) -> None:
    case = dictionary_case
    job = await _request_case_job(case)

    async def lose_lease() -> None:
        values = {
            "expiry": {"lease_expires_at": datetime.now(UTC) - timedelta(seconds=1)},
            "owner": {"lease_owner_id": "replacement-worker"},
            "version": {"lease_version": 99},
            "token": {"lease_token_hash": "a" * 64},
        }[fence_change]
        async with case.database.session(case.principal) as session:
            await session.execute(
                update(KnowledgeDictionaryJobModel)
                .where(KnowledgeDictionaryJobModel.id == job.id)
                .values(**values)
            )

    provider = HookedChatProvider(lose_lease)
    assert await _case_runner(case, provider).run_once() == "stale"
    assert len(provider.requests) == 1
    async with case.database.session(case.principal) as session:
        assert (
            await session.scalar(select(func.count()).select_from(KnowledgeDictionaryEntryModel))
            == 0
        )
    stored = await case.jobs.get_for_principal(case.principal, case.course.id, job.id)
    assert stored.completed_concept_keys == []


@pytest.mark.integration
async def test_dictionary_publication_checkpoint_survives_runner_cancellation(
    dictionary_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = dictionary_case
    case.jobs = KnowledgeDictionaryJobRepository(
        case.database, runner_id="request-resume", max_attempts=2
    )
    job = await _request_case_job(case, keys=(case.keys[0],))
    runner = _case_runner(case, FakeChatProvider())

    async def crash_after_publication(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(runner._jobs, "update_checkpoint", crash_after_publication)
    with pytest.raises(asyncio.CancelledError):
        await runner.run_once()
    stored = await case.jobs.get_for_principal(case.principal, case.course.id, job.id)
    assert stored.completed_concept_keys == [case.keys[0]]
    service = KnowledgeDictionaryService(case.database)
    first = await service.get_entry(case.principal, case.course.id, case.keys[0])
    async with case.database.session(case.principal) as session:
        await session.execute(
            update(KnowledgeDictionaryJobModel)
            .where(KnowledgeDictionaryJobModel.id == job.id)
            .values(
                lease_expires_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )
    recovered_provider = FakeChatProvider()
    assert await _case_runner(case, recovered_provider).run_once() == "succeeded"
    assert recovered_provider.requests == [], "already published concepts must not be billed twice"
    current = await service.get_entry(case.principal, case.course.id, case.keys[0])
    assert current.id == first.id and current.version == 1


@pytest.mark.integration
async def test_dictionary_heartbeat_cancels_inflight_superseded_provider(
    dictionary_case: SimpleNamespace,
) -> None:
    case = dictionary_case
    await _request_case_job(case)
    entered, cancelled = asyncio.Event(), asyncio.Event()

    async def wait_until_cancelled() -> None:
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    provider = HookedChatProvider(wait_until_cancelled)
    task = asyncio.create_task(_case_runner(case, provider).run_once())
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        await _request_case_job(case)
        assert await asyncio.wait_for(task, timeout=5) == "stale"
        assert cancelled.is_set()
        assert len(provider.requests) == 1
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
