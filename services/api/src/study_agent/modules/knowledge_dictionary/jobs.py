"""Durable per-concept knowledge dictionary generation jobs."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import and_, func, select, update

from study_agent.config import Settings
from study_agent.identity.principal import AuthenticationMethod, Principal
from study_agent.infrastructure.db.models import (
    CourseModel,
    KnowledgeDictionaryJobModel,
    UserModel,
)
from study_agent.infrastructure.db.models.core import new_id
from study_agent.infrastructure.db.session import Database
from study_agent.modules.jobs.lease import hash_lease_token, new_lease_token
from study_agent.modules.knowledge_dictionary.evidence import (
    PROMPT_VERSION,
    build_evidence_bundle,
)
from study_agent.modules.knowledge_dictionary.generation import (
    DictionaryCandidate,
    DictionaryGenerationError,
    generate_dictionary_draft,
)
from study_agent.modules.knowledge_dictionary.service import (
    DictionaryLeaseLost,
    DictionaryPublicationFence,
    DictionarySourceChanged,
    KnowledgeDictionaryNotFound,
    KnowledgeDictionaryService,
)
from study_agent.modules.knowledge_graph import KnowledgeGraph, KnowledgeGraphService
from study_agent.modules.retrieval.tokenizer import ChineseTokenizer
from study_agent.providers.errors import ProviderError, ProviderErrorCode
from study_agent.providers.factory import ProviderRegistry
from study_agent.providers.protocols import JsonCompletionProvider

JOB_PENDING = "pending"
JOB_RUNNING = "running"
JOB_RETRY_WAIT = "retry_wait"
JOB_PARTIAL_SUCCESS = "partial_success"
JOB_SUCCEEDED = "succeeded"
JOB_STALE = "stale"
JOB_FAILED = "failed"
JOB_CANCELLED = "cancelled"
ACTIVE_JOB_STATUSES = (JOB_PENDING, JOB_RUNNING, JOB_RETRY_WAIT)


class KnowledgeDictionaryJobError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class DictionaryJobWork:
    job_id: str
    user_id: str
    subject: str
    authentication_method: str
    course_id: str
    source_fingerprint: str
    requested_concept_keys: tuple[str, ...]
    completed_concept_keys: tuple[str, ...]
    failed_concepts: tuple[dict[str, Any], ...]
    attempt: int
    max_attempts: int
    owner_id: str
    lease_token: str
    lease_version: int


@dataclass(frozen=True, slots=True)
class DictionaryJobStatus:
    id: str
    status: str
    source_fingerprint: str
    requested_count: int
    completed_count: int
    failed_count: int
    attempt_count: int
    failure_code: str | None
    runner_enabled: bool
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


def graph_source_fingerprint(graph: KnowledgeGraph) -> str:
    documents = sorted(
        [node.document_id, node.revision_id]
        for node in graph.nodes
        if node.kind.value == "document" and node.document_id and node.revision_id
    )
    payload = {
        "course_id": graph.course_id,
        "tokenizer_version": graph.tokenizer_version,
        "documents": documents,
        "source_chunk_count": graph.source_chunk_count,
        "prompt_version": PROMPT_VERSION,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _worker_principal(work: DictionaryJobWork) -> Principal:
    return Principal(
        subject=work.subject,
        authentication_method=AuthenticationMethod(work.authentication_method),
    )


class KnowledgeDictionaryJobRepository:
    def __init__(
        self,
        database: Database,
        *,
        runner_id: str,
        lease_seconds: int = 300,
        max_attempts: int = 3,
    ) -> None:
        if not runner_id.strip():
            raise ValueError("runner_id must not be empty")
        if lease_seconds <= 0:
            raise ValueError("knowledge dictionary lease must be positive")
        self._database = database
        self._runner_id = runner_id
        self._lease = timedelta(seconds=lease_seconds)
        self._max_attempts = max(1, max_attempts)

    async def claim(self) -> DictionaryJobWork | None:
        now = datetime.now(UTC)
        async with self._database.worker_session(self._runner_id) as session:
            # A crashed final attempt cannot be reclaimed; terminate it so it
            # does not remain an active job forever. Preserve its checkpoint.
            await session.execute(
                update(KnowledgeDictionaryJobModel)
                .where(
                    KnowledgeDictionaryJobModel.status == JOB_RUNNING,
                    KnowledgeDictionaryJobModel.lease_expires_at <= now,
                    KnowledgeDictionaryJobModel.attempt_count
                    >= KnowledgeDictionaryJobModel.max_attempts,
                )
                .values(
                    status=JOB_FAILED,
                    failure_code="ATTEMPTS_EXHAUSTED",
                    completed_at=now,
                    lease_owner_id=None,
                    lease_token_hash=None,
                    lease_expires_at=None,
                )
            )
            job = cast(
                KnowledgeDictionaryJobModel | None,
                await session.scalar(
                    select(KnowledgeDictionaryJobModel)
                    .where(
                        KnowledgeDictionaryJobModel.attempt_count
                        < KnowledgeDictionaryJobModel.max_attempts,
                        (
                            and_(
                                KnowledgeDictionaryJobModel.status.in_(
                                    (JOB_PENDING, JOB_RETRY_WAIT)
                                ),
                                KnowledgeDictionaryJobModel.available_at <= now,
                            )
                            | and_(
                                KnowledgeDictionaryJobModel.status == JOB_RUNNING,
                                KnowledgeDictionaryJobModel.lease_expires_at.is_not(None),
                                KnowledgeDictionaryJobModel.lease_expires_at <= now,
                            )
                        ),
                    )
                    .order_by(
                        KnowledgeDictionaryJobModel.available_at,
                        KnowledgeDictionaryJobModel.created_at,
                        KnowledgeDictionaryJobModel.id,
                    )
                    .limit(1)
                    .with_for_update(skip_locked=True, of=KnowledgeDictionaryJobModel)
                ),
            )
            if job is None:
                return None
            owner = await session.get(UserModel, job.user_id)
            if owner is None:
                job.status = JOB_FAILED
                job.failure_code = "JOB_OWNER_UNAVAILABLE"
                job.completed_at = now
                return None
            token = new_lease_token()
            job.status = JOB_RUNNING
            job.attempt_count += 1
            job.lease_owner_id = self._runner_id
            job.lease_token_hash = hash_lease_token(token)
            job.lease_version += 1
            job.lease_expires_at = now + self._lease
            job.heartbeat_at = now
            job.failure_code = None
            return DictionaryJobWork(
                job_id=job.id,
                user_id=job.user_id,
                subject=owner.subject,
                authentication_method=owner.authentication_method,
                course_id=job.course_id,
                source_fingerprint=job.source_fingerprint,
                requested_concept_keys=tuple(job.requested_concept_keys),
                completed_concept_keys=tuple(job.completed_concept_keys),
                failed_concepts=tuple(job.failed_concepts),
                attempt=job.attempt_count,
                max_attempts=job.max_attempts,
                owner_id=self._runner_id,
                lease_token=token,
                lease_version=job.lease_version,
            )

    async def _fenced_update(
        self,
        work: DictionaryJobWork,
        values: dict[str, Any],
    ) -> bool:
        async with self._database.worker_session(self._runner_id) as session:
            result = await session.execute(
                update(KnowledgeDictionaryJobModel)
                .where(
                    KnowledgeDictionaryJobModel.id == work.job_id,
                    KnowledgeDictionaryJobModel.status == JOB_RUNNING,
                    KnowledgeDictionaryJobModel.lease_expires_at > func.clock_timestamp(),
                    KnowledgeDictionaryJobModel.lease_owner_id == self._runner_id,
                    KnowledgeDictionaryJobModel.lease_owner_id == work.owner_id,
                    KnowledgeDictionaryJobModel.lease_version == work.lease_version,
                    KnowledgeDictionaryJobModel.lease_token_hash
                    == hash_lease_token(work.lease_token),
                )
                .values(**values)
            )
            return bool(getattr(result, "rowcount", 0))

    async def heartbeat(self, work: DictionaryJobWork) -> bool:
        now = datetime.now(UTC)
        return await self._fenced_update(
            work,
            {"heartbeat_at": now, "lease_expires_at": now + self._lease},
        )

    async def update_checkpoint(
        self,
        work: DictionaryJobWork,
        *,
        completed: tuple[str, ...],
        failed: tuple[dict[str, Any], ...],
    ) -> bool:
        now = datetime.now(UTC)
        return await self._fenced_update(
            work,
            {
                "completed_concept_keys": list(completed),
                "failed_concepts": list(failed),
                "heartbeat_at": now,
                "lease_expires_at": now + self._lease,
            },
        )

    async def finish(
        self,
        work: DictionaryJobWork,
        *,
        status: str,
        completed: tuple[str, ...],
        failed: tuple[dict[str, Any], ...],
        failure_code: str | None = None,
    ) -> bool:
        return await self._fenced_update(
            work,
            {
                "status": status,
                "completed_concept_keys": list(completed),
                "failed_concepts": list(failed),
                "failure_code": failure_code[:128] if failure_code else None,
                "completed_at": datetime.now(UTC),
                "lease_owner_id": None,
                "lease_token_hash": None,
                "lease_expires_at": None,
            },
        )

    async def mark_stale(self, work: DictionaryJobWork, code: str) -> bool:
        return await self._fenced_update(
            work,
            {
                "status": JOB_STALE,
                "failure_code": code[:128],
                "completed_at": datetime.now(UTC),
                "lease_owner_id": None,
                "lease_token_hash": None,
                "lease_expires_at": None,
            },
        )

    async def request(
        self,
        principal: Principal,
        course_id: str,
        *,
        concept_keys: tuple[str, ...],
        max_concepts: int,
        source_fingerprint: str,
    ) -> KnowledgeDictionaryJobModel:
        async with self._database.session(principal) as session:
            course = await session.scalar(
                select(CourseModel)
                .join(UserModel, UserModel.id == CourseModel.user_id)
                .where(
                    CourseModel.id == course_id,
                    CourseModel.lifecycle == "active",
                    CourseModel.deleted_at.is_(None),
                    UserModel.subject == principal.subject,
                    UserModel.authentication_method == principal.authentication_method.value,
                )
                .with_for_update(of=CourseModel, key_share=True)
            )
            if course is None:
                raise KnowledgeDictionaryNotFound
            now = datetime.now(UTC)
            await session.execute(
                update(KnowledgeDictionaryJobModel)
                .where(
                    KnowledgeDictionaryJobModel.user_id == course.user_id,
                    KnowledgeDictionaryJobModel.course_id == course.id,
                    KnowledgeDictionaryJobModel.status.in_(ACTIVE_JOB_STATUSES),
                )
                .values(
                    status=JOB_STALE,
                    failure_code="SUPERSEDED_BY_NEW_JOB",
                    completed_at=now,
                    lease_owner_id=None,
                    lease_token_hash=None,
                    lease_expires_at=None,
                )
            )
            job = KnowledgeDictionaryJobModel(
                user_id=course.user_id,
                course_id=course.id,
                status=JOB_PENDING,
                source_fingerprint=source_fingerprint,
                requested_concept_keys=list(concept_keys[:max_concepts]),
                max_attempts=self._max_attempts,
            )
            session.add(job)
            await session.flush()
            return job

    async def latest_for_course(
        self,
        principal: Principal,
        course_id: str,
    ) -> KnowledgeDictionaryJobModel | None:
        async with self._database.session(principal) as session:
            course = await session.scalar(
                select(CourseModel)
                .join(UserModel, UserModel.id == CourseModel.user_id)
                .where(
                    CourseModel.id == course_id,
                    CourseModel.lifecycle == "active",
                    CourseModel.deleted_at.is_(None),
                    UserModel.subject == principal.subject,
                    UserModel.authentication_method == principal.authentication_method.value,
                )
            )
            if course is None:
                return None
            return cast(
                KnowledgeDictionaryJobModel | None,
                await session.scalar(
                    select(KnowledgeDictionaryJobModel)
                    .where(
                        KnowledgeDictionaryJobModel.user_id == course.user_id,
                        KnowledgeDictionaryJobModel.course_id == course.id,
                    )
                    .order_by(
                        KnowledgeDictionaryJobModel.created_at.desc(),
                        KnowledgeDictionaryJobModel.id,
                    )
                    .limit(1)
                ),
            )

    async def get_for_principal(
        self,
        principal: Principal,
        course_id: str,
        job_id: str,
    ) -> KnowledgeDictionaryJobModel | None:
        async with self._database.session(principal) as session:
            course = await session.scalar(
                select(CourseModel)
                .join(UserModel, UserModel.id == CourseModel.user_id)
                .where(
                    CourseModel.id == course_id,
                    CourseModel.lifecycle == "active",
                    CourseModel.deleted_at.is_(None),
                    UserModel.subject == principal.subject,
                    UserModel.authentication_method == principal.authentication_method.value,
                )
            )
            if course is None:
                return None
            return cast(
                KnowledgeDictionaryJobModel | None,
                await session.scalar(
                    select(KnowledgeDictionaryJobModel).where(
                        KnowledgeDictionaryJobModel.id == job_id,
                        KnowledgeDictionaryJobModel.user_id == course.user_id,
                        KnowledgeDictionaryJobModel.course_id == course.id,
                    )
                ),
            )


def job_status(
    job: KnowledgeDictionaryJobModel | None,
    *,
    runner_enabled: bool,
) -> DictionaryJobStatus | None:
    if job is None:
        return None
    return DictionaryJobStatus(
        id=job.id,
        status=job.status,
        source_fingerprint=job.source_fingerprint,
        requested_count=len(job.requested_concept_keys),
        completed_count=len(job.completed_concept_keys),
        failed_count=len(job.failed_concepts),
        attempt_count=job.attempt_count,
        failure_code=job.failure_code,
        runner_enabled=runner_enabled,
        created_at=job.created_at,
        updated_at=job.updated_at,
        completed_at=job.completed_at,
    )


class KnowledgeDictionaryJobRunner:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        *,
        provider_registry: ProviderRegistry | None = None,
        runner_id: str | None = None,
        heartbeat_seconds: float = 30.0,
    ) -> None:
        self._database = database
        self._settings = settings
        self._provider_registry = provider_registry
        self._runner_id = runner_id or f"knowledge-dictionary-{new_id()[:8]}"
        self._jobs = KnowledgeDictionaryJobRepository(
            database,
            runner_id=self._runner_id,
            lease_seconds=settings.knowledge_dictionary_runner_lease_seconds,
            max_attempts=settings.knowledge_dictionary_build_max_attempts,
        )
        self._heartbeat_seconds = min(
            max(0.01, heartbeat_seconds), settings.knowledge_dictionary_runner_lease_seconds / 3
        )
        self._graph_service = KnowledgeGraphService(
            database,
            ChineseTokenizer(settings.course_terms),
        )
        self._dictionary_service = KnowledgeDictionaryService(database)

    async def run_once(self) -> str | None:
        work = await self._jobs.claim()
        if work is None:
            return None
        processing = asyncio.create_task(self._run_claimed(work))
        heartbeat = asyncio.create_task(self._maintain_lease(work))
        try:
            done, _ = await asyncio.wait(
                (processing, heartbeat), return_when=asyncio.FIRST_COMPLETED
            )
            if processing in done:
                return await processing
            else:
                # A superseded/reclaimed/expired worker must stop model work.
                processing.cancel()
                await asyncio.gather(processing, return_exceptions=True)
                return JOB_STALE
        finally:
            processing.cancel()
            heartbeat.cancel()
            await asyncio.gather(processing, heartbeat, return_exceptions=True)

    async def _maintain_lease(self, work: DictionaryJobWork) -> None:
        while True:
            await asyncio.sleep(self._heartbeat_seconds)
            if not await self._jobs.heartbeat(work):
                return

    async def _run_claimed(self, work: DictionaryJobWork) -> str:
        principal = _worker_principal(work)
        completed = list(work.completed_concept_keys)
        failed = list(work.failed_concepts)
        try:
            graph = await self._graph_service.get_course_graph(
                principal,
                work.course_id,
                node_limit=100,
                edge_limit=300,
            )
            if graph_source_fingerprint(graph) != work.source_fingerprint:
                await self._jobs.mark_stale(work, "SOURCE_CHANGED")
                return JOB_STALE
            provider = self._provider()
            concept_by_key = {node.id: node for node in graph.nodes if node.kind.value == "concept"}
            candidates = self._candidates(graph)
            requested = work.requested_concept_keys or tuple(concept_by_key)
            for concept_key in requested:
                if concept_key in completed:
                    continue
                if not await self._jobs.heartbeat(work):
                    raise DictionaryLeaseLost
                concept = concept_by_key.get(concept_key)
                if concept is None:
                    failed.append({"concept_key": concept_key, "code": "CONCEPT_NOT_FOUND"})
                    if not await self._jobs.update_checkpoint(
                        work,
                        completed=tuple(completed),
                        failed=tuple(failed),
                    ):
                        raise DictionaryLeaseLost
                    continue
                try:
                    bundle = await build_evidence_bundle(
                        self._database,
                        principal,
                        concept=concept,
                        tokenizer_version=graph.tokenizer_version,
                        max_chunks=self._settings.knowledge_dictionary_max_evidence_chunks,
                        max_chars=self._settings.knowledge_dictionary_max_evidence_chars,
                    )
                    if bundle is None:
                        raise DictionarySourceChanged
                    # Validate ownership before every provider attempt, including
                    # the retry for malformed model output.
                    repair_reason = None
                    for attempt in range(2):
                        if not await self._jobs.heartbeat(work):
                            raise DictionaryLeaseLost
                        try:
                            generated = await generate_dictionary_draft(
                                provider,
                                bundle,
                                candidates,
                                max_attempts=1,
                                repair_reason=repair_reason,
                            )
                            break
                        except DictionaryGenerationError as exc:
                            repair_reason = str(exc)
                            if attempt == 1:
                                raise
                    await self._dictionary_service.save_generated_entry(
                        principal,
                        work.course_id,
                        concept_key=concept_key,
                        bundle=bundle,
                        claims=generated.draft.claims,
                        prompt_version=PROMPT_VERSION,
                        provider_alias=self._settings.chat_provider,
                        provider_model=generated.provider_model,
                        usage=generated.usage,
                        fence=DictionaryPublicationFence(
                            job_id=work.job_id,
                            owner_id=work.owner_id,
                            lease_version=work.lease_version,
                            lease_token=work.lease_token,
                        ),
                    )
                    completed.append(concept_key)
                except (DictionaryLeaseLost, DictionarySourceChanged):
                    raise
                except Exception as exc:
                    failed.append(
                        {
                            "concept_key": concept_key,
                            "code": type(exc).__name__,
                            "message": str(exc)[:180],
                        }
                    )
                if not await self._jobs.update_checkpoint(
                    work,
                    completed=tuple(completed),
                    failed=tuple(failed),
                ):
                    raise DictionaryLeaseLost
            if completed and failed:
                status = JOB_PARTIAL_SUCCESS
            elif completed:
                status = JOB_SUCCEEDED
            elif failed:
                status = JOB_FAILED
            else:
                status = JOB_SUCCEEDED
            if not await self._jobs.finish(
                work,
                status=status,
                completed=tuple(completed),
                failed=tuple(failed),
                failure_code=None if status != JOB_FAILED else "ALL_CONCEPTS_FAILED",
            ):
                raise DictionaryLeaseLost
            return status
        except DictionaryLeaseLost:
            return JOB_STALE
        except DictionarySourceChanged:
            await self._jobs.mark_stale(work, "SOURCE_CHANGED")
            return JOB_STALE
        except ProviderError as exc:
            await self._jobs.finish(
                work,
                status=JOB_FAILED,
                completed=tuple(completed),
                failed=tuple(failed),
                failure_code=exc.code.value,
            )
            return JOB_FAILED
        except KnowledgeDictionaryNotFound:
            await self._jobs.finish(
                work,
                status=JOB_FAILED,
                completed=tuple(completed),
                failed=tuple(failed),
                failure_code="COURSE_NOT_FOUND",
            )
            return JOB_FAILED
        except Exception as exc:
            await self._jobs.finish(
                work,
                status=JOB_FAILED,
                completed=tuple(completed),
                failed=tuple(failed),
                failure_code=f"KNOWLEDGE_DICTIONARY_FAILED:{type(exc).__name__}",
            )
            return JOB_FAILED

    def _provider(self) -> JsonCompletionProvider:
        if self._provider_registry is None:
            raise ProviderError(
                ProviderErrorCode.NOT_CONFIGURED,
                provider=self._settings.chat_provider,
                retryable=False,
            )
        provider = self._provider_registry.chat()
        if not isinstance(provider, JsonCompletionProvider):
            raise ProviderError(
                ProviderErrorCode.NOT_CONFIGURED,
                provider=self._settings.chat_provider,
                retryable=False,
            )
        return provider

    @staticmethod
    def _candidates(graph: KnowledgeGraph) -> tuple[DictionaryCandidate, ...]:
        concepts = [node for node in graph.nodes if node.kind.value == "concept"]
        incident: dict[str, int] = {}
        for edge in graph.edges:
            if edge.kind.value == "mentions":
                continue
            incident[edge.source] = incident.get(edge.source, 0) + 1
            incident[edge.target] = incident.get(edge.target, 0) + 1
        ordered = sorted(
            concepts,
            key=lambda node: (
                not node.search_aliases,
                -incident.get(node.id, 0),
                -(node.frequency or 0),
                node.label,
            ),
        )
        return tuple(DictionaryCandidate(key=node.id, label=node.label) for node in ordered[:40])

    async def drain(self, *, limit: int = 10) -> list[str]:
        outcomes: list[str] = []
        for _ in range(limit):
            outcome = await self.run_once()
            if outcome is None:
                break
            outcomes.append(outcome)
        return outcomes

    async def any_active_jobs(self) -> bool:
        async with self._database.worker_session(self._runner_id) as session:
            count = await session.scalar(
                select(func.count())
                .select_from(KnowledgeDictionaryJobModel)
                .where(KnowledgeDictionaryJobModel.status.in_(ACTIVE_JOB_STATUSES))
            )
        return bool(count)


__all__ = [
    "ACTIVE_JOB_STATUSES",
    "JOB_FAILED",
    "JOB_PARTIAL_SUCCESS",
    "JOB_PENDING",
    "JOB_RETRY_WAIT",
    "JOB_RUNNING",
    "JOB_STALE",
    "JOB_SUCCEEDED",
    "DictionaryJobStatus",
    "DictionaryJobWork",
    "KnowledgeDictionaryJobRepository",
    "KnowledgeDictionaryJobRunner",
    "graph_source_fingerprint",
    "job_status",
]
