"""Read and persistence service for evidence-backed course dictionary entries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from study_agent.identity.principal import Principal
from study_agent.infrastructure.db.models import (
    CourseModel,
    DocumentModel,
    KnowledgeDictionaryClaimEvidenceModel,
    KnowledgeDictionaryClaimModel,
    KnowledgeDictionaryEntryModel,
    KnowledgeDictionaryJobModel,
    RevisionChunkModel,
    UserModel,
)
from study_agent.infrastructure.db.session import Database
from study_agent.modules.jobs.lease import hash_lease_token
from study_agent.modules.knowledge_dictionary.evidence import DictionaryEvidenceBundle
from study_agent.modules.knowledge_dictionary.generation import DictionaryClaimDraft


class KnowledgeDictionaryNotFound(LookupError):
    """The requested course or active dictionary entry is not visible."""


class DictionaryLeaseLost(RuntimeError):
    """The generation worker no longer owns a live job lease."""


class DictionarySourceChanged(RuntimeError):
    """The evidence is no longer current and must not be published."""


@dataclass(frozen=True, slots=True)
class DictionaryPublicationFence:
    job_id: str
    owner_id: str
    lease_version: int
    lease_token: str


@dataclass(frozen=True, slots=True)
class DictionaryEvidenceView:
    id: str
    document_id: str
    document_name: str
    revision_id: str
    chunk_id: str
    locator_kind: str
    page_ordinal: int
    section_path: tuple[str, ...]
    chunk_ordinal: int
    quote: str


@dataclass(frozen=True, slots=True)
class DictionaryClaimView:
    id: str
    kind: str
    text: str
    constraint_kind: str | None
    relation_type: str | None
    target_concept_key: str | None
    ordinal: int
    evidence: tuple[DictionaryEvidenceView, ...]


@dataclass(frozen=True, slots=True)
class DictionaryEntryView:
    id: str
    course_id: str
    concept_key: str
    version: int
    status: str
    stale: bool
    source_fingerprint: str
    prompt_version: str
    provider_alias: str
    provider_model: str
    usage: dict[str, Any]
    failure_code: str | None
    failure_summary: str | None
    created_at: datetime
    updated_at: datetime
    activated_at: datetime | None
    claims: tuple[DictionaryClaimView, ...]


@dataclass(frozen=True, slots=True)
class DictionaryVersionSummary:
    id: str
    version: int
    status: str
    stale: bool
    provider_model: str
    created_at: datetime
    activated_at: datetime | None


def _visible_course_query(principal: Principal, course_id: str) -> Select[tuple[CourseModel]]:
    return (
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


class KnowledgeDictionaryService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def get_entry(
        self,
        principal: Principal,
        course_id: str,
        concept_key: str,
        *,
        version: int | None = None,
    ) -> DictionaryEntryView:
        async with self._database.session(principal) as session:
            course = await session.scalar(_visible_course_query(principal, course_id))
            if course is None:
                raise KnowledgeDictionaryNotFound
            entry_filter = [
                KnowledgeDictionaryEntryModel.user_id == course.user_id,
                KnowledgeDictionaryEntryModel.course_id == course.id,
                KnowledgeDictionaryEntryModel.concept_key == concept_key,
            ]
            if version is None:
                entry_filter.append(KnowledgeDictionaryEntryModel.status == "active")
            else:
                entry_filter.append(KnowledgeDictionaryEntryModel.version == version)
            entry = await session.scalar(
                select(KnowledgeDictionaryEntryModel)
                .where(*entry_filter)
                .order_by(KnowledgeDictionaryEntryModel.version.desc())
                .limit(1)
            )
            if entry is None:
                raise KnowledgeDictionaryNotFound
            return await self._entry_view(session, entry)

    async def list_versions(
        self,
        principal: Principal,
        course_id: str,
        concept_key: str,
    ) -> tuple[DictionaryVersionSummary, ...]:
        async with self._database.session(principal) as session:
            course = await session.scalar(_visible_course_query(principal, course_id))
            if course is None:
                raise KnowledgeDictionaryNotFound
            entries = list(
                await session.scalars(
                    select(KnowledgeDictionaryEntryModel)
                    .where(
                        KnowledgeDictionaryEntryModel.user_id == course.user_id,
                        KnowledgeDictionaryEntryModel.course_id == course.id,
                        KnowledgeDictionaryEntryModel.concept_key == concept_key,
                    )
                    .order_by(KnowledgeDictionaryEntryModel.version.desc())
                )
            )
            summaries: list[DictionaryVersionSummary] = []
            for entry in entries:
                stale = await self._entry_is_stale(session, entry)
                summaries.append(
                    DictionaryVersionSummary(
                        id=entry.id,
                        version=entry.version,
                        status=entry.status,
                        stale=stale,
                        provider_model=entry.provider_model,
                        created_at=entry.created_at,
                        activated_at=entry.activated_at,
                    )
                )
            return tuple(summaries)

    async def _entry_view(
        self,
        session: AsyncSession,
        entry: KnowledgeDictionaryEntryModel,
    ) -> DictionaryEntryView:
        claims = list(
            await session.scalars(
                select(KnowledgeDictionaryClaimModel)
                .where(
                    KnowledgeDictionaryClaimModel.entry_id == entry.id,
                    KnowledgeDictionaryClaimModel.user_id == entry.user_id,
                    KnowledgeDictionaryClaimModel.course_id == entry.course_id,
                )
                .order_by(KnowledgeDictionaryClaimModel.ordinal, KnowledgeDictionaryClaimModel.id)
            )
        )
        evidence_rows = (
            list(
                await session.scalars(
                    select(KnowledgeDictionaryClaimEvidenceModel)
                    .where(
                        KnowledgeDictionaryClaimEvidenceModel.claim_id.in_(
                            [claim.id for claim in claims]
                        ),
                        KnowledgeDictionaryClaimEvidenceModel.user_id == entry.user_id,
                        KnowledgeDictionaryClaimEvidenceModel.course_id == entry.course_id,
                    )
                    .order_by(
                        KnowledgeDictionaryClaimEvidenceModel.ordinal,
                        KnowledgeDictionaryClaimEvidenceModel.id,
                    )
                )
            )
            if claims
            else []
        )
        evidence_by_claim: dict[str, list[DictionaryEvidenceView]] = {}
        for evidence in evidence_rows:
            evidence_by_claim.setdefault(evidence.claim_id, []).append(
                DictionaryEvidenceView(
                    id=evidence.id,
                    document_id=evidence.document_id,
                    document_name=evidence.document_name,
                    revision_id=evidence.revision_id,
                    chunk_id=evidence.chunk_id,
                    locator_kind=evidence.locator_kind,
                    page_ordinal=evidence.page_ordinal,
                    section_path=tuple(evidence.section_path),
                    chunk_ordinal=evidence.chunk_ordinal,
                    quote=evidence.quote,
                )
            )
        return DictionaryEntryView(
            id=entry.id,
            course_id=entry.course_id,
            concept_key=entry.concept_key,
            version=entry.version,
            status=entry.status,
            stale=await self._entry_is_stale(session, entry, evidence_rows),
            source_fingerprint=entry.source_fingerprint,
            prompt_version=entry.prompt_version,
            provider_alias=entry.provider_alias,
            provider_model=entry.provider_model,
            usage=dict(entry.usage),
            failure_code=entry.failure_code,
            failure_summary=entry.failure_summary,
            created_at=entry.created_at,
            updated_at=entry.updated_at,
            activated_at=entry.activated_at,
            claims=tuple(
                DictionaryClaimView(
                    id=claim.id,
                    kind=claim.kind,
                    text=claim.text,
                    constraint_kind=claim.constraint_kind,
                    relation_type=claim.relation_type,
                    target_concept_key=claim.target_concept_key,
                    ordinal=claim.ordinal,
                    evidence=tuple(evidence_by_claim.get(claim.id, [])),
                )
                for claim in claims
            ),
        )

    async def _entry_is_stale(
        self,
        session: AsyncSession,
        entry: KnowledgeDictionaryEntryModel,
        evidence_rows: list[KnowledgeDictionaryClaimEvidenceModel] | None = None,
    ) -> bool:
        if evidence_rows is None:
            evidence_rows = list(
                await session.scalars(
                    select(KnowledgeDictionaryClaimEvidenceModel).where(
                        KnowledgeDictionaryClaimEvidenceModel.claim_id.in_(
                            select(KnowledgeDictionaryClaimModel.id).where(
                                KnowledgeDictionaryClaimModel.entry_id == entry.id
                            )
                        )
                    )
                )
            )
        if not evidence_rows:
            return True
        chunk_ids = [evidence.chunk_id for evidence in evidence_rows]
        chunks = {
            chunk.id: chunk
            for chunk in await session.scalars(
                select(RevisionChunkModel).where(RevisionChunkModel.id.in_(chunk_ids))
            )
        }
        documents = {
            document.id: document
            for document in await session.scalars(
                select(DocumentModel).where(
                    DocumentModel.id.in_([evidence.document_id for evidence in evidence_rows])
                )
            )
        }
        for evidence in evidence_rows:
            chunk = chunks.get(evidence.chunk_id)
            document = documents.get(evidence.document_id)
            if (
                chunk is None
                or document is None
                or document.deleted_at is not None
                or document.review_status != "approved"
                or document.corpus_role != "corpus"
                or document.active_revision_id != evidence.revision_id
                or chunk.revision_id != evidence.revision_id
                or chunk.content_sha256 != evidence.content_sha256
            ):
                return True
        return False

    async def save_generated_entry(
        self,
        principal: Principal,
        course_id: str,
        *,
        concept_key: str,
        bundle: DictionaryEvidenceBundle,
        claims: tuple[DictionaryClaimDraft, ...],
        prompt_version: str,
        provider_alias: str,
        provider_model: str,
        usage: dict[str, int],
        fence: DictionaryPublicationFence | None = None,
    ) -> str:
        if not claims or not any(claim.kind == "definition" for claim in claims):
            raise ValueError("dictionary entry requires a cited definition")
        async with self._database.session(principal) as session:
            # Match activation's course -> document order. NO KEY UPDATE also
            # permits foreign-key checks performed by document deletion.
            course = await session.scalar(
                _visible_course_query(principal, course_id).with_for_update(
                    of=CourseModel,
                    key_share=True,
                )
            )
            if course is None:
                raise KnowledgeDictionaryNotFound
            job = None
            if fence is not None:
                job = await session.scalar(
                    select(KnowledgeDictionaryJobModel)
                    .where(
                        KnowledgeDictionaryJobModel.id == fence.job_id,
                        KnowledgeDictionaryJobModel.user_id == course.user_id,
                        KnowledgeDictionaryJobModel.course_id == course.id,
                    )
                    .with_for_update(of=KnowledgeDictionaryJobModel)
                )
                self._assert_publication_lease(job, fence)
            await self._assert_current_sources(session, course, bundle)
            if fence is not None:
                self._assert_publication_lease(job, fence)
            previous_version = await session.scalar(
                select(func.max(KnowledgeDictionaryEntryModel.version)).where(
                    KnowledgeDictionaryEntryModel.user_id == course.user_id,
                    KnowledgeDictionaryEntryModel.course_id == course.id,
                    KnowledgeDictionaryEntryModel.concept_key == concept_key,
                )
            )
            entry = KnowledgeDictionaryEntryModel(
                user_id=course.user_id,
                course_id=course.id,
                concept_key=concept_key,
                version=int(previous_version or 0) + 1,
                status="building",
                source_fingerprint=bundle.source_fingerprint,
                prompt_version=prompt_version,
                provider_alias=provider_alias,
                provider_model=provider_model,
                usage=dict(usage),
            )
            session.add(entry)
            await session.flush()
            chunks_by_handle = {chunk.handle: chunk for chunk in bundle.chunks}
            for ordinal, claim in enumerate(claims):
                claim_model = KnowledgeDictionaryClaimModel(
                    entry_id=entry.id,
                    user_id=entry.user_id,
                    course_id=entry.course_id,
                    kind=claim.kind,
                    text=claim.text,
                    constraint_kind=claim.constraint_kind,
                    relation_type=claim.relation_type,
                    target_concept_key=claim.target_concept_key,
                    ordinal=ordinal,
                )
                session.add(claim_model)
                await session.flush()
                for evidence_ordinal, handle in enumerate(claim.evidence_handles):
                    source = chunks_by_handle.get(handle)
                    if source is None:
                        raise ValueError("claim references an unknown evidence handle")
                    session.add(
                        KnowledgeDictionaryClaimEvidenceModel(
                            claim_id=claim_model.id,
                            user_id=entry.user_id,
                            course_id=entry.course_id,
                            document_id=source.document_id,
                            revision_id=source.revision_id,
                            chunk_id=source.chunk_id,
                            document_name=source.document_name,
                            locator_kind=source.locator_kind,
                            page_ordinal=source.page_ordinal,
                            section_path=list(source.section_path),
                            chunk_ordinal=source.chunk_ordinal,
                            quote=source.quote,
                            content_sha256=source.content_sha256,
                            ordinal=evidence_ordinal,
                        )
                    )
            await session.execute(
                update(KnowledgeDictionaryEntryModel)
                .where(
                    KnowledgeDictionaryEntryModel.course_id == entry.course_id,
                    KnowledgeDictionaryEntryModel.concept_key == concept_key,
                    KnowledgeDictionaryEntryModel.status == "active",
                    KnowledgeDictionaryEntryModel.id != entry.id,
                )
                .values(status="superseded")
            )
            entry.status = "active"
            entry.activated_at = datetime.now(UTC)
            if fence is not None:
                self._assert_publication_lease(job, fence)
                assert job is not None
                job.completed_concept_keys = list(
                    dict.fromkeys([*job.completed_concept_keys, concept_key])
                )
            await session.flush()
            return str(entry.id)

    @staticmethod
    def _assert_publication_lease(
        job: KnowledgeDictionaryJobModel | None,
        fence: DictionaryPublicationFence,
    ) -> None:
        if (
            job is None
            or job.status != "running"
            or job.lease_owner_id != fence.owner_id
            or job.lease_version != fence.lease_version
            or job.lease_token_hash != hash_lease_token(fence.lease_token)
            or job.lease_expires_at is None
            or job.lease_expires_at <= datetime.now(UTC)
        ):
            raise DictionaryLeaseLost

    @staticmethod
    async def _assert_current_sources(
        session: AsyncSession,
        course: CourseModel,
        bundle: DictionaryEvidenceBundle,
    ) -> None:
        if not bundle.chunks:
            raise DictionarySourceChanged
        documents = {
            row.id: row
            for row in await session.scalars(
                select(DocumentModel)
                .where(
                    DocumentModel.id.in_([item.document_id for item in bundle.chunks]),
                    DocumentModel.user_id == course.user_id,
                    DocumentModel.course_id == course.id,
                )
                .order_by(DocumentModel.id)
                .with_for_update(of=DocumentModel)
            )
        }
        chunks = {
            row.id: row
            for row in await session.scalars(
                select(RevisionChunkModel)
                .where(RevisionChunkModel.id.in_([item.chunk_id for item in bundle.chunks]))
                .order_by(RevisionChunkModel.id)
                .with_for_update(of=RevisionChunkModel)
            )
        }
        for source in bundle.chunks:
            document, chunk = documents.get(source.document_id), chunks.get(source.chunk_id)
            if (
                document is None
                or chunk is None
                or document.deleted_at is not None
                or document.review_status != "approved"
                or document.corpus_role != "corpus"
                or document.active_revision_id != source.revision_id
                or chunk.revision_id != source.revision_id
                or chunk.content_sha256 != source.content_sha256
            ):
                raise DictionarySourceChanged


__all__ = [
    "DictionaryClaimView",
    "DictionaryEntryView",
    "DictionaryEvidenceView",
    "DictionaryVersionSummary",
    "KnowledgeDictionaryNotFound",
    "KnowledgeDictionaryService",
]
