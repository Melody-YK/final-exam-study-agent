"""Durable, recoverable semantic map rebuild jobs.

The job table is the only build-status source: `semantic_map_versions` stays an
immutable published resource. Claim, heartbeat, save, and publish are all fenced
by `(owner, lease_version, token)`, and publication additionally requires the
requested source generation to still be current.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from study_agent.identity.principal import AuthenticationMethod, Principal
from study_agent.infrastructure.db.models import (
    ChunkEmbeddingModel,
    CourseModel,
    SemanticMapCurrentModel,
    SemanticMapJobModel,
    SemanticMapVersionModel,
    UserModel,
)
from study_agent.infrastructure.db.models.core import new_id
from study_agent.infrastructure.db.session import Database
from study_agent.modules.jobs.lease import hash_lease_token, new_lease_token
from study_agent.modules.semantic_map.state import (
    advance_source_generation,
    ensure_source_generation,
    read_source_generation,
)

ACTION_REBUILD = "rebuild"
ACTION_INVALIDATE_ONLY = "invalidate_only"

JOB_PENDING = "pending"
JOB_RUNNING = "running"
JOB_RETRY_WAIT = "retry_wait"
JOB_SUCCEEDED = "succeeded"
JOB_STALE = "stale"
JOB_FAILED = "failed"
JOB_CANCELLED = "cancelled"

ACTIVE_JOB_STATUSES = (JOB_PENDING, JOB_RUNNING, JOB_RETRY_WAIT)


@dataclass(frozen=True, slots=True)
class SemanticMapJobWork:
    """Fencing material for one claimed build attempt."""

    job_id: str
    user_id: str
    subject: str
    authentication_method: str
    course_id: str
    action: str
    requested_source_generation: int
    requested_embedding_model_id: str | None
    attempt: int
    max_attempts: int
    owner_id: str
    lease_token: str
    lease_version: int


@dataclass(frozen=True, slots=True)
class SemanticMapBuildStatus:
    """Safe, user-facing build summary."""

    status: str
    action: str
    requested_source_generation: int
    attempt_count: int
    failure_code: str | None
    updated_at: datetime


class SemanticMapJobNotClaimable(RuntimeError):
    """The requested course has no rebuildable source yet."""


async def _preferred_model_id(
    session: AsyncSession,
    *,
    user_id: str,
    course_id: str,
) -> str | None:
    """Resolve the embedding model a rebuild should reuse.

    Prefer the model of the currently published map; otherwise reuse the model of
    any stored course embedding. Never guess from lexical metadata.
    """

    current_model = await session.scalar(
        select(SemanticMapVersionModel.embedding_model_id)
        .join(
            SemanticMapCurrentModel,
            and_(
                SemanticMapCurrentModel.map_version_id == SemanticMapVersionModel.id,
                SemanticMapCurrentModel.user_id == SemanticMapVersionModel.user_id,
                SemanticMapCurrentModel.course_id == SemanticMapVersionModel.course_id,
            ),
        )
        .where(
            SemanticMapCurrentModel.user_id == user_id,
            SemanticMapCurrentModel.course_id == course_id,
        )
        .limit(1)
    )
    if current_model is not None:
        return str(current_model)
    stored_model = await session.scalar(
        select(ChunkEmbeddingModel.embedding_model_id)
        .where(
            ChunkEmbeddingModel.user_id == user_id,
            ChunkEmbeddingModel.course_id == course_id,
        )
        .limit(1)
    )
    return None if stored_model is None else str(stored_model)


async def enqueue_map_job(
    session: AsyncSession,
    *,
    user_id: str,
    course_id: str,
    generation: int,
    max_attempts: int = 3,
) -> SemanticMapJobModel:
    """Coalesce older requests and enqueue the newest generation for this course."""

    model_id = await _preferred_model_id(session, user_id=user_id, course_id=course_id)
    now = datetime.now(UTC)
    await session.execute(
        update(SemanticMapJobModel)
        .where(
            SemanticMapJobModel.user_id == user_id,
            SemanticMapJobModel.course_id == course_id,
            SemanticMapJobModel.status.in_(ACTIVE_JOB_STATUSES),
        )
        .values(
            status=JOB_STALE,
            failure_code="SUPERSEDED_BY_NEWER_SOURCE",
            completed_at=now,
            lease_owner_id=None,
            lease_token_hash=None,
            lease_expires_at=None,
        )
    )
    job = SemanticMapJobModel(
        id=new_id(),
        user_id=user_id,
        course_id=course_id,
        # Without a resolvable embedding model there is nothing to rebuild. Record
        # it as a terminal invalidate-only entry instead of leaving claimable work
        # that could never succeed.
        action=ACTION_REBUILD if model_id is not None else ACTION_INVALIDATE_ONLY,
        status=JOB_PENDING if model_id is not None else JOB_FAILED,
        failure_code=None if model_id is not None else "NO_EMBEDDING_MODEL",
        completed_at=None if model_id is not None else now,
        requested_source_generation=generation,
        requested_embedding_model_id=model_id,
        max_attempts=max(1, max_attempts),
        available_at=now,
    )
    session.add(job)
    await session.flush()
    return job


async def register_source_change(
    session: AsyncSession,
    *,
    user_id: str,
    course_id: str,
    max_attempts: int = 3,
) -> int:
    """Advance the source generation and enqueue its rebuild in one transaction."""

    generation = await advance_source_generation(session, user_id=user_id, course_id=course_id)
    await enqueue_map_job(
        session,
        user_id=user_id,
        course_id=course_id,
        generation=generation,
        max_attempts=max_attempts,
    )
    return generation


class SemanticMapJobRepository:
    """Principal-scoped job reads plus worker-scoped claim and finish paths."""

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
            raise ValueError("semantic map lease must be positive")
        self._database = database
        self._runner_id = runner_id
        self._lease = timedelta(seconds=lease_seconds)
        self._max_attempts = max(1, max_attempts)

    async def claim(self) -> SemanticMapJobWork | None:
        now = datetime.now(UTC)
        async with self._database.worker_session(self._runner_id) as session:
            job = cast(
                SemanticMapJobModel | None,
                await session.scalar(
                    select(SemanticMapJobModel)
                    .where(
                        SemanticMapJobModel.action == ACTION_REBUILD,
                        SemanticMapJobModel.attempt_count < SemanticMapJobModel.max_attempts,
                        (
                            and_(
                                SemanticMapJobModel.status.in_((JOB_PENDING, JOB_RETRY_WAIT)),
                                SemanticMapJobModel.available_at <= now,
                            )
                            | and_(
                                SemanticMapJobModel.status == JOB_RUNNING,
                                SemanticMapJobModel.lease_expires_at.is_not(None),
                                SemanticMapJobModel.lease_expires_at <= now,
                            )
                        ),
                    )
                    .order_by(
                        SemanticMapJobModel.available_at,
                        SemanticMapJobModel.created_at,
                        SemanticMapJobModel.id,
                    )
                    .limit(1)
                    .with_for_update(skip_locked=True, of=SemanticMapJobModel)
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
            generation = await read_source_generation(
                session,
                user_id=job.user_id,
                course_id=job.course_id,
                for_update=True,
            )
            if generation is None or generation != job.requested_source_generation:
                job.status = JOB_STALE
                job.failure_code = "SOURCE_CHANGED"
                job.completed_at = now
                job.lease_owner_id = None
                job.lease_token_hash = None
                job.lease_expires_at = None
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
            return SemanticMapJobWork(
                job_id=job.id,
                user_id=job.user_id,
                subject=owner.subject,
                authentication_method=owner.authentication_method,
                course_id=job.course_id,
                action=job.action,
                requested_source_generation=job.requested_source_generation,
                requested_embedding_model_id=job.requested_embedding_model_id,
                attempt=job.attempt_count,
                max_attempts=job.max_attempts,
                owner_id=self._runner_id,
                lease_token=token,
                lease_version=job.lease_version,
            )

    async def _fenced_update(
        self,
        work: SemanticMapJobWork,
        values: dict[str, Any],
    ) -> bool:
        async with self._database.worker_session(self._runner_id) as session:
            result = await session.execute(
                update(SemanticMapJobModel)
                .where(
                    SemanticMapJobModel.id == work.job_id,
                    SemanticMapJobModel.status == JOB_RUNNING,
                    SemanticMapJobModel.lease_owner_id == work.owner_id,
                    SemanticMapJobModel.lease_version == work.lease_version,
                    SemanticMapJobModel.lease_token_hash == hash_lease_token(work.lease_token),
                )
                .values(**values)
            )
            return bool(getattr(result, "rowcount", 0))

    async def heartbeat(self, work: SemanticMapJobWork) -> bool:
        now = datetime.now(UTC)
        return await self._fenced_update(
            work,
            {"heartbeat_at": now, "lease_expires_at": now + self._lease},
        )

    async def mark_succeeded(self, work: SemanticMapJobWork, *, map_version_id: str | None) -> bool:
        return await self._fenced_update(
            work,
            {
                "status": JOB_SUCCEEDED,
                "map_version_id": map_version_id,
                "completed_at": datetime.now(UTC),
                "lease_owner_id": None,
                "lease_token_hash": None,
                "lease_expires_at": None,
            },
        )

    async def mark_stale(self, work: SemanticMapJobWork, code: str) -> bool:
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

    async def mark_failed(self, work: SemanticMapJobWork, code: str) -> bool:
        return await self._fenced_update(
            work,
            {
                "status": JOB_FAILED,
                "failure_code": code[:128],
                "completed_at": datetime.now(UTC),
                "lease_owner_id": None,
                "lease_token_hash": None,
                "lease_expires_at": None,
            },
        )

    async def mark_retry(self, work: SemanticMapJobWork, code: str, delay_seconds: int) -> bool:
        now = datetime.now(UTC)
        terminal = work.attempt >= work.max_attempts
        return await self._fenced_update(
            work,
            {
                "status": JOB_FAILED if terminal else JOB_RETRY_WAIT,
                "failure_code": code[:128],
                "available_at": now + timedelta(seconds=max(1, delay_seconds)),
                "completed_at": now if terminal else None,
                "lease_owner_id": None,
                "lease_token_hash": None,
                "lease_expires_at": None,
            },
        )

    async def current_generation_unchanged(self, work: SemanticMapJobWork) -> bool:
        async with self._database.worker_session(self._runner_id) as session:
            generation = await read_source_generation(
                session,
                user_id=work.user_id,
                course_id=work.course_id,
            )
            return generation == work.requested_source_generation

    async def latest_for_course(
        self,
        principal: Principal,
        course_id: str,
    ) -> SemanticMapJobModel | None:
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
                SemanticMapJobModel | None,
                await session.scalar(
                    select(SemanticMapJobModel)
                    .where(
                        SemanticMapJobModel.user_id == course.user_id,
                        SemanticMapJobModel.course_id == course.id,
                    )
                    .order_by(SemanticMapJobModel.created_at.desc())
                    .limit(1)
                ),
            )

    async def request_rebuild(
        self,
        principal: Principal,
        course_id: str,
        *,
        max_attempts: int | None = None,
    ) -> SemanticMapJobModel:
        """Idempotently enqueue a rebuild of the course's current generation."""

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
                raise LookupError("course is not visible to the principal")
            generation = await read_source_generation(
                session,
                user_id=course.user_id,
                course_id=course.id,
            )
            existing = cast(
                SemanticMapJobModel | None,
                await session.scalar(
                    select(SemanticMapJobModel)
                    .where(
                        SemanticMapJobModel.user_id == course.user_id,
                        SemanticMapJobModel.course_id == course.id,
                        SemanticMapJobModel.status.in_(ACTIVE_JOB_STATUSES),
                    )
                    .order_by(SemanticMapJobModel.created_at.desc())
                    .limit(1)
                ),
            )
            if existing is not None and (
                existing.requested_source_generation == generation
                and existing.action == ACTION_REBUILD
            ):
                return existing
            if generation is None:
                # An explicit rebuild request is the sanctioned backfill trigger for
                # a course that predates the source-generation contract.
                generation = await ensure_source_generation(
                    session,
                    user_id=course.user_id,
                    course_id=course.id,
                )
            return await enqueue_map_job(
                session,
                user_id=course.user_id,
                course_id=course.id,
                generation=generation,
                max_attempts=max_attempts or self._max_attempts,
            )


def build_status_summary(job: SemanticMapJobModel | None) -> SemanticMapBuildStatus | None:
    if job is None:
        return None
    return SemanticMapBuildStatus(
        status=job.status,
        action=job.action,
        requested_source_generation=job.requested_source_generation,
        attempt_count=job.attempt_count,
        failure_code=job.failure_code,
        updated_at=job.updated_at,
    )


class SemanticMapJobRunner:
    """Claim one rebuild at a time and publish its immutable version."""

    def __init__(
        self,
        database: Database,
        *,
        repository_lease_seconds: int = 300,
        max_attempts: int = 3,
        retry_delay_seconds: int = 30,
        runner_id: str | None = None,
        heartbeat_seconds: float = 30.0,
    ) -> None:
        self._database = database
        self._runner_id = runner_id or f"semantic-map-{new_id()[:8]}"
        self._jobs = SemanticMapJobRepository(
            database,
            runner_id=self._runner_id,
            lease_seconds=repository_lease_seconds,
            max_attempts=max_attempts,
        )
        self._retry_delay = retry_delay_seconds
        self._heartbeat_seconds = max(1.0, heartbeat_seconds)

    async def run_once(self) -> str | None:
        """Run at most one job; returns the terminal status or None when idle."""

        work = await self._jobs.claim()
        if work is None:
            return None
        # Imported lazily so the module stays import-light for API call paths.
        from study_agent.modules.semantic_map.repository import (
            SemanticMapModelUnavailable,
            SemanticMapNotFound,
            SemanticMapRepository,
            SemanticMapSourceChanged,
        )
        from study_agent.modules.semantic_map.service import (
            SemanticMapBuildUnavailable,
            SemanticMapService,
        )

        started = time.monotonic()
        repository = SemanticMapRepository(self._database)
        service = SemanticMapService(repository)
        try:
            model = await repository.resolve_model(
                _worker_principal(work),
                embedding_model_id=work.requested_embedding_model_id,
            )
            semantic_map = await service.build_course_map(
                _worker_principal(work),
                work.course_id,
                model=model,
            )
            if not await self._jobs.current_generation_unchanged(work):
                await self._jobs.mark_stale(work, "SOURCE_CHANGED")
                return JOB_STALE
            if semantic_map.version_id is None:
                await self._jobs.mark_retry(work, "SEMANTIC_MAP_VERSION_MISSING", self._retry_delay)
                return JOB_RETRY_WAIT
            await self._jobs.mark_succeeded(work, map_version_id=semantic_map.version_id)
            _log(work, "succeeded", time.monotonic() - started)
            return JOB_SUCCEEDED
        except SemanticMapSourceChanged:
            await self._jobs.mark_stale(work, "SOURCE_CHANGED")
            return JOB_STALE
        except SemanticMapBuildUnavailable as exc:
            await self._jobs.mark_failed(work, str(exc) or "SOURCE_INCOMPLETE")
            return JOB_FAILED
        except (SemanticMapNotFound, SemanticMapModelUnavailable) as exc:
            await self._jobs.mark_failed(work, type(exc).__name__)
            return JOB_FAILED
        except (LookupError, OSError, RuntimeError, ValueError) as exc:
            code = f"SEMANTIC_MAP_BUILD_FAILED:{type(exc).__name__}"
            await self._jobs.mark_retry(work, code, self._retry_delay)
            _log(work, "retry", time.monotonic() - started)
            return JOB_RETRY_WAIT

    async def heartbeat(self, work: SemanticMapJobWork) -> bool:
        return await self._jobs.heartbeat(work)

    async def drain(self, *, limit: int = 10) -> list[str]:
        outcomes: list[str] = []
        for _ in range(limit):
            outcome = await self.run_once()
            if outcome is None:
                break
            outcomes.append(outcome)
        return outcomes

    async def any_active_jobs(self) -> bool:
        """Cheap readiness probe used by the poll loop and API status."""

        async with self._database.worker_session(self._runner_id) as session:
            count = await session.scalar(
                select(func.count())
                .select_from(SemanticMapJobModel)
                .where(SemanticMapJobModel.status.in_(ACTIVE_JOB_STATUSES))
            )
        return bool(count)


def _worker_principal(work: SemanticMapJobWork) -> Principal:
    """Build a Principal that matches the job owner's stored identity."""

    return Principal(
        subject=work.subject,
        authentication_method=AuthenticationMethod(work.authentication_method),
    )


def _log(work: SemanticMapJobWork, outcome: str, elapsed: float) -> None:
    print(
        f"[semantic-map-runner] job={work.job_id} course={work.course_id} "
        f"generation={work.requested_source_generation} attempt={work.attempt} "
        f"outcome={outcome} elapsed={elapsed:.1f}s",
        flush=True,
    )


__all__ = [
    "ACTION_INVALIDATE_ONLY",
    "ACTION_REBUILD",
    "ACTIVE_JOB_STATUSES",
    "JOB_FAILED",
    "JOB_PENDING",
    "JOB_RETRY_WAIT",
    "JOB_RUNNING",
    "JOB_STALE",
    "JOB_SUCCEEDED",
    "SemanticMapBuildStatus",
    "SemanticMapJobNotClaimable",
    "SemanticMapJobRepository",
    "SemanticMapJobRunner",
    "SemanticMapJobWork",
    "build_status_summary",
    "enqueue_map_job",
    "register_source_change",
]
