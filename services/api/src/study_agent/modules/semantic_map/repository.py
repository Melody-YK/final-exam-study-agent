"""Principal-scoped persistence for semantic map sources and versions."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from study_agent.identity.principal import Principal
from study_agent.infrastructure.db.models import (
    ChunkEmbeddingModel,
    CourseModel,
    DocumentModel,
    DocumentRevisionModel,
    EmbeddingModelModel,
    RevisionChunkModel,
    SemanticMapCurrentModel,
    SemanticMapPointModel,
    SemanticMapVersionModel,
    UserModel,
)
from study_agent.infrastructure.db.models.core import new_id
from study_agent.infrastructure.db.session import Database
from study_agent.modules.ingestion.index_runner import EmbeddingModelIdentity
from study_agent.modules.semantic_map.fingerprint import (
    SOURCE_FINGERPRINT_VERSION,
    ActiveDocumentSnapshot,
    ActiveEmbeddingSnapshot,
    EmbeddingSnapshot,
    SourceChunkSnapshot,
    source_fingerprint,
)
from study_agent.modules.semantic_map.state import (
    ensure_source_generation as ensure_source_generation_in_session,
)
from study_agent.modules.semantic_map.state import read_source_generation


class SemanticMapNotFound(LookupError):
    """The requested course is not visible to the principal."""


class SemanticMapModelUnavailable(LookupError):
    """No unambiguous stored embedding model is available for the source."""


class SemanticMapSourceChanged(RuntimeError):
    """The source changed while a candidate projection was being published."""


REASON_SOURCE_STATE_INITIALIZATION_REQUIRED = "SOURCE_STATE_INITIALIZATION_REQUIRED"
REASON_MAP_NOT_BUILT = "SEMANTIC_MAP_NOT_BUILT"
REASON_NO_ACTIVE_EMBEDDINGS = "NO_ACTIVE_EMBEDDINGS"
REASON_INCOMPLETE_EMBEDDINGS = "INCOMPLETE_EMBEDDINGS"
REASON_MALFORMED_EMBEDDING = "MALFORMED_EMBEDDING"
REASON_SOURCE_CHANGED = "SOURCE_CHANGED"


@dataclass(frozen=True, slots=True)
class SourceLoad:
    snapshot: ActiveEmbeddingSnapshot
    missing_chunk_ids: tuple[str, ...]
    malformed_chunk_ids: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return (
            not self.missing_chunk_ids
            and not self.malformed_chunk_ids
            and bool(self.snapshot.embeddings)
            and bool(self.snapshot.chunks)
        )

    @property
    def reason_code(self) -> str | None:
        if self.complete:
            return None
        if self.malformed_chunk_ids:
            return REASON_MALFORMED_EMBEDDING
        if not self.snapshot.chunks or not self.snapshot.embeddings:
            return REASON_NO_ACTIVE_EMBEDDINGS
        return REASON_INCOMPLETE_EMBEDDINGS


@dataclass(frozen=True, slots=True)
class SemanticMapReadState:
    """Metadata-only view of a course map, without loading any vectors."""

    user_id: str
    course_id: str
    source_generation: int | None
    version: SemanticMapVersionModel | None
    version_is_current: bool
    stored_point_count: int
    active_chunk_count: int
    embedded_chunk_count: int

    @property
    def source_complete(self) -> bool:
        return self.active_chunk_count > 0 and self.active_chunk_count == self.embedded_chunk_count


@dataclass(frozen=True, slots=True)
class SemanticMapModelSpec:
    id: str
    provider: str
    model: str
    dimensions: int
    distance: str
    contract_version: str

    def as_identity(self) -> EmbeddingModelIdentity:
        return EmbeddingModelIdentity(
            id=self.id,
            provider=self.provider,
            model=self.model,
            dimensions=self.dimensions,
            distance=self.distance,
            contract_version=self.contract_version,
        )


class SemanticMapRepository:
    """Keep map persistence behind explicit Principal-bound query methods."""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def resolve_model(
        self,
        principal: Principal,
        *,
        embedding_model_id: str | None = None,
        provider: str | None = None,
        model_name: str | None = None,
        dimensions: int | None = None,
    ) -> SemanticMapModelSpec:
        async with self._database.session(principal) as session:
            return await self.resolve_model_in_session(
                session,
                embedding_model_id=embedding_model_id,
                provider=provider,
                model_name=model_name,
                dimensions=dimensions,
            )

    async def resolve_model_in_session(
        self,
        session: AsyncSession,
        *,
        embedding_model_id: str | None = None,
        provider: str | None = None,
        model_name: str | None = None,
        dimensions: int | None = None,
    ) -> SemanticMapModelSpec:
        statement = select(EmbeddingModelModel).where(EmbeddingModelModel.status == "active")
        if embedding_model_id is not None:
            statement = statement.where(EmbeddingModelModel.id == embedding_model_id)
        if provider is not None:
            statement = statement.where(EmbeddingModelModel.provider_alias == provider)
        if model_name is not None:
            statement = statement.where(EmbeddingModelModel.model_name == model_name)
        if dimensions is not None:
            statement = statement.where(EmbeddingModelModel.dimensions == dimensions)
        models = list((await session.scalars(statement.order_by(EmbeddingModelModel.id))).all())
        if not models:
            raise SemanticMapModelUnavailable("no active embedding model matches the request")
        if len(models) != 1:
            raise SemanticMapModelUnavailable("embedding model selection is ambiguous")
        model = models[0]
        return SemanticMapModelSpec(
            id=model.id,
            provider=model.provider_alias,
            model=model.model_name,
            dimensions=model.dimensions,
            distance=model.distance_function,
            contract_version=model.contract_version,
        )

    async def load_source(
        self,
        principal: Principal,
        course_id: str,
        *,
        model: SemanticMapModelSpec,
    ) -> SourceLoad:
        async with self._database.session(principal) as session:
            return await self.load_source_in_session(
                session,
                principal,
                course_id,
                model=model,
            )

    async def load_source_in_session(
        self,
        session: AsyncSession,
        principal: Principal,
        course_id: str,
        *,
        model: SemanticMapModelSpec,
        lock_sources: bool = False,
    ) -> SourceLoad:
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
            raise SemanticMapNotFound

        document_statement = (
            select(DocumentModel, DocumentRevisionModel)
            .join(
                DocumentRevisionModel,
                and_(
                    DocumentRevisionModel.id == DocumentModel.active_revision_id,
                    DocumentRevisionModel.document_id == DocumentModel.id,
                ),
            )
            .where(
                DocumentModel.user_id == course.user_id,
                DocumentModel.course_id == course.id,
                DocumentModel.deleted_at.is_(None),
                DocumentModel.corpus_role == "corpus",
                DocumentModel.review_status == "approved",
                DocumentModel.status == "ready",
                DocumentModel.active_revision_id.is_not(None),
            )
            .order_by(
                DocumentModel.id,
                DocumentRevisionModel.id,
            )
        )
        if lock_sources:
            document_statement = document_statement.with_for_update(of=DocumentModel)
        document_rows = list((await session.execute(document_statement)).tuples())
        documents = tuple(
            ActiveDocumentSnapshot(
                user_id=course.user_id,
                course_id=course.id,
                document_id=document.id,
                document_name=document.filename,
                deletion_epoch=document.deletion_epoch,
                revision_id=revision.id,
            )
            for document, revision in document_rows
        )
        revision_ids = tuple(item.revision_id for item in documents)
        chunk_models: list[RevisionChunkModel] = []
        if revision_ids:
            chunk_models = list(
                (
                    await session.scalars(
                        select(RevisionChunkModel)
                        .where(RevisionChunkModel.revision_id.in_(revision_ids))
                        .order_by(
                            RevisionChunkModel.revision_id,
                            RevisionChunkModel.ordinal,
                            RevisionChunkModel.id,
                        )
                    )
                ).all()
            )
        chunks = tuple(
            SourceChunkSnapshot(
                document_id=document.document_id,
                revision_id=chunk.revision_id,
                chunk_id=chunk.id,
                chunk_ordinal=chunk.ordinal,
                content_sha256=chunk.content_sha256,
            )
            for document in documents
            for chunk in chunk_models
            if chunk.revision_id == document.revision_id
        )
        chunk_keys = {(item.chunk_id, item.revision_id) for item in chunks}

        embedding_models: list[ChunkEmbeddingModel] = []
        if chunk_keys:
            embedding_models = list(
                (
                    await session.scalars(
                        select(ChunkEmbeddingModel)
                        .where(
                            ChunkEmbeddingModel.user_id == course.user_id,
                            ChunkEmbeddingModel.course_id == course.id,
                            ChunkEmbeddingModel.embedding_model_id == model.id,
                            ChunkEmbeddingModel.dimensions == model.dimensions,
                            ChunkEmbeddingModel.revision_id.in_(revision_ids),
                        )
                        .order_by(ChunkEmbeddingModel.chunk_id, ChunkEmbeddingModel.id)
                    )
                ).all()
            )
        document_by_revision = {item.revision_id: item for item in documents}
        chunk_by_key = {(item.id, item.revision_id): item for item in chunk_models}
        embeddings: list[EmbeddingSnapshot] = []
        malformed_chunk_ids: list[str] = []
        for embedding in embedding_models:
            key = (embedding.chunk_id, embedding.revision_id)
            chunk = chunk_by_key.get(key)
            document = document_by_revision.get(embedding.revision_id)
            if key not in chunk_keys or chunk is None or document is None:
                continue
            vector = tuple(float(value) for value in cast(Sequence[float], embedding.embedding))
            if len(vector) != model.dimensions or any(not math.isfinite(value) for value in vector):
                # Fail closed: a malformed vector makes the source incomplete instead
                # of being silently dropped into a partially published map.
                malformed_chunk_ids.append(embedding.chunk_id)
                continue
            embeddings.append(
                EmbeddingSnapshot(
                    embedding_row_id=embedding.id,
                    user_id=embedding.user_id,
                    course_id=embedding.course_id,
                    document_id=document.document_id,
                    document_name=document.document_name,
                    deletion_epoch=document.deletion_epoch,
                    revision_id=embedding.revision_id,
                    chunk_id=embedding.chunk_id,
                    chunk_ordinal=chunk.ordinal,
                    text=chunk.text,
                    locator_kind=chunk.locator_kind,
                    page_ordinal=chunk.page_ordinal,
                    section_path=tuple(str(value) for value in chunk.section_path),
                    content_sha256=chunk.content_sha256,
                    vector=vector,
                )
            )

        embedding_keys = {(item.chunk_id, item.revision_id) for item in embeddings}
        missing = tuple(
            item.chunk_id
            for item in chunks
            if (item.chunk_id, item.revision_id) not in embedding_keys
        )
        model_identity = model.as_identity()
        fingerprint = source_fingerprint(
            user_id=course.user_id,
            course_id=course.id,
            model=model_identity,
            documents=documents,
            chunks=chunks,
            embeddings=embeddings,
        )
        return SourceLoad(
            snapshot=ActiveEmbeddingSnapshot(
                user_id=course.user_id,
                course_id=course.id,
                model=model_identity,
                documents=documents,
                chunks=chunks,
                embeddings=tuple(embeddings),
                source_fingerprint=fingerprint,
            ),
            missing_chunk_ids=missing,
            malformed_chunk_ids=tuple(malformed_chunk_ids),
        )

    async def create_building_version(
        self,
        principal: Principal,
        snapshot: ActiveEmbeddingSnapshot,
        *,
        source_generation: int,
        algorithm: str,
        algorithm_version: str,
        parameters: dict[str, object],
        random_seed: int | None,
        bounds: dict[str, float],
    ) -> SemanticMapVersionModel:
        async with self._database.session(principal) as session:
            model = SemanticMapVersionModel(
                id=new_id(),
                user_id=snapshot.user_id,
                course_id=snapshot.course_id,
                embedding_model_id=snapshot.model.id,
                dimensions=snapshot.model.dimensions,
                distance_function=snapshot.model.distance,
                provider_alias=snapshot.model.provider,
                model_name=snapshot.model.model,
                contract_version=snapshot.model.contract_version,
                source_fingerprint=snapshot.source_fingerprint,
                source_fingerprint_version=SOURCE_FINGERPRINT_VERSION,
                source_generation=source_generation,
                point_count=len(snapshot.embeddings),
                algorithm=algorithm,
                algorithm_version=algorithm_version,
                parameters=parameters,
                random_seed=random_seed,
                bounds=bounds,
                status="building",
                attempt_count=1,
            )
            session.add(model)
            await session.flush()
            await session.refresh(model)
            return model

    async def save_points(
        self,
        principal: Principal,
        version: SemanticMapVersionModel,
        points: Sequence[SemanticMapPointModel],
    ) -> None:
        async with self._database.session(principal) as session:
            persisted = await session.scalar(
                select(SemanticMapVersionModel)
                .where(
                    SemanticMapVersionModel.id == version.id,
                    SemanticMapVersionModel.user_id == version.user_id,
                    SemanticMapVersionModel.course_id == version.course_id,
                )
                .with_for_update()
            )
            if persisted is None or persisted.status != "building":
                raise SemanticMapSourceChanged
            if any(
                point.user_id != persisted.user_id
                or point.course_id != persisted.course_id
                or point.map_version_id != persisted.id
                for point in points
            ):
                raise SemanticMapSourceChanged
            session.add_all(points)
            await session.flush()

    async def publish(
        self,
        principal: Principal,
        version_id: str,
        snapshot: ActiveEmbeddingSnapshot,
        *,
        model: SemanticMapModelSpec,
    ) -> SemanticMapVersionModel:
        async with self._database.session(principal) as session:
            course = await session.scalar(
                select(CourseModel)
                .where(
                    CourseModel.id == snapshot.course_id,
                    CourseModel.user_id == snapshot.user_id,
                    CourseModel.lifecycle == "active",
                    CourseModel.deleted_at.is_(None),
                )
                .with_for_update(of=CourseModel)
            )
            if course is None:
                raise SemanticMapSourceChanged
            candidate = await session.scalar(
                select(SemanticMapVersionModel)
                .where(
                    SemanticMapVersionModel.id == version_id,
                    SemanticMapVersionModel.user_id == snapshot.user_id,
                    SemanticMapVersionModel.course_id == snapshot.course_id,
                    SemanticMapVersionModel.status == "building",
                )
                .with_for_update()
            )
            if candidate is None:
                raise SemanticMapSourceChanged
            current_source = await self.load_source_in_session(
                session,
                principal,
                snapshot.course_id,
                model=model,
                lock_sources=True,
            )
            stored_point_count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(SemanticMapPointModel)
                    .where(SemanticMapPointModel.map_version_id == candidate.id)
                )
                or 0
            )
            generation = await read_source_generation(
                session,
                user_id=snapshot.user_id,
                course_id=snapshot.course_id,
                for_update=True,
            )
            if (
                generation is None
                or generation != candidate.source_generation
                or not current_source.complete
                or current_source.snapshot.source_fingerprint != snapshot.source_fingerprint
                or stored_point_count != candidate.point_count
            ):
                candidate.status = "stale"
                candidate.failure_code = "SOURCE_CHANGED"
                return candidate
            current = await session.scalar(
                select(SemanticMapCurrentModel)
                .where(
                    SemanticMapCurrentModel.user_id == snapshot.user_id,
                    SemanticMapCurrentModel.course_id == snapshot.course_id,
                )
                .with_for_update()
            )
            if current is not None:
                previous = await session.scalar(
                    select(SemanticMapVersionModel)
                    .where(SemanticMapVersionModel.id == current.map_version_id)
                    .with_for_update()
                )
                if previous is not None and previous.id != candidate.id:
                    previous.status = "superseded"
                current.map_version_id = candidate.id
                current.updated_at = datetime.now(UTC)
            else:
                session.add(
                    SemanticMapCurrentModel(
                        user_id=snapshot.user_id,
                        course_id=snapshot.course_id,
                        map_version_id=candidate.id,
                    )
                )
            candidate.status = "active"
            candidate.activated_at = datetime.now(UTC)
            await session.flush()
            await session.refresh(candidate)
            return candidate

    async def mark_failed(self, principal: Principal, version_id: str, code: str) -> None:
        async with self._database.session(principal) as session:
            version = await session.scalar(
                select(SemanticMapVersionModel)
                .join(CourseModel, CourseModel.id == SemanticMapVersionModel.course_id)
                .join(UserModel, UserModel.id == SemanticMapVersionModel.user_id)
                .where(
                    SemanticMapVersionModel.id == version_id,
                    CourseModel.user_id == SemanticMapVersionModel.user_id,
                    CourseModel.deleted_at.is_(None),
                    UserModel.subject == principal.subject,
                    UserModel.authentication_method == principal.authentication_method.value,
                )
            )
            if version is not None and version.status == "building":
                version.status = "failed"
                version.failure_code = code[:128]

    async def ensure_source_generation(self, principal: Principal, course_id: str) -> int:
        """Initialize generation 1 for an explicit build/backfill of a visible course."""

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
                raise SemanticMapNotFound
            return await ensure_source_generation_in_session(
                session,
                user_id=course.user_id,
                course_id=course.id,
            )

    async def read_current_state(
        self,
        principal: Principal,
        course_id: str,
    ) -> SemanticMapReadState:
        """Read map metadata and cheap aggregate coverage without touching vectors."""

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
                raise SemanticMapNotFound
            generation = await read_source_generation(
                session,
                user_id=course.user_id,
                course_id=course.id,
            )
            current = await session.scalar(
                select(SemanticMapCurrentModel).where(
                    SemanticMapCurrentModel.user_id == course.user_id,
                    SemanticMapCurrentModel.course_id == course.id,
                )
            )
            if current is None:
                latest = await session.scalar(
                    select(SemanticMapVersionModel)
                    .where(
                        SemanticMapVersionModel.user_id == course.user_id,
                        SemanticMapVersionModel.course_id == course.id,
                    )
                    .order_by(SemanticMapVersionModel.created_at.desc())
                    .limit(1)
                )
                return await self._read_state(
                    session,
                    course=course,
                    generation=generation,
                    version=latest,
                    version_is_current=False,
                )
            version = await session.scalar(
                select(SemanticMapVersionModel).where(
                    SemanticMapVersionModel.id == current.map_version_id,
                    SemanticMapVersionModel.user_id == course.user_id,
                    SemanticMapVersionModel.course_id == course.id,
                    SemanticMapVersionModel.status == "active",
                )
            )
            return await self._read_state(
                session,
                course=course,
                generation=generation,
                version=version,
                version_is_current=version is not None,
            )

    async def _read_state(
        self,
        session: AsyncSession,
        *,
        course: CourseModel,
        generation: int | None,
        version: SemanticMapVersionModel | None,
        version_is_current: bool,
    ) -> SemanticMapReadState:
        stored_point_count = 0
        if version is not None:
            stored_point_count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(SemanticMapPointModel)
                    .where(
                        SemanticMapPointModel.map_version_id == version.id,
                        SemanticMapPointModel.user_id == course.user_id,
                        SemanticMapPointModel.course_id == course.id,
                    )
                )
                or 0
            )
        active_chunks, embedded_chunks = await self._active_source_counts(
            session,
            user_id=course.user_id,
            course_id=course.id,
            model_id=version.embedding_model_id if version is not None else None,
            dimensions=version.dimensions if version is not None else None,
        )
        return SemanticMapReadState(
            user_id=course.user_id,
            course_id=course.id,
            source_generation=generation,
            version=version,
            version_is_current=version_is_current,
            stored_point_count=stored_point_count,
            active_chunk_count=active_chunks,
            embedded_chunk_count=embedded_chunks,
        )

    async def _active_source_counts(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        course_id: str,
        model_id: str | None,
        dimensions: int | None,
    ) -> tuple[int, int]:
        """Count active chunks and their stored embeddings with two aggregate queries."""

        active_document = and_(
            DocumentModel.user_id == user_id,
            DocumentModel.course_id == course_id,
            DocumentModel.deleted_at.is_(None),
            DocumentModel.corpus_role == "corpus",
            DocumentModel.review_status == "approved",
            DocumentModel.status == "ready",
            DocumentModel.active_revision_id.is_not(None),
        )
        active_chunks = int(
            await session.scalar(
                select(func.count())
                .select_from(RevisionChunkModel)
                .join(
                    DocumentModel,
                    DocumentModel.active_revision_id == RevisionChunkModel.revision_id,
                )
                .where(active_document)
            )
            or 0
        )
        embedded_chunks = 0
        if active_chunks and model_id is not None and dimensions is not None:
            embedded_chunks = int(
                await session.scalar(
                    select(func.count())
                    .select_from(ChunkEmbeddingModel)
                    .join(
                        DocumentModel,
                        and_(
                            DocumentModel.id == ChunkEmbeddingModel.document_id,
                            DocumentModel.active_revision_id == ChunkEmbeddingModel.revision_id,
                        ),
                    )
                    .where(
                        active_document,
                        ChunkEmbeddingModel.user_id == user_id,
                        ChunkEmbeddingModel.course_id == course_id,
                        ChunkEmbeddingModel.embedding_model_id == model_id,
                        ChunkEmbeddingModel.dimensions == dimensions,
                    )
                )
                or 0
            )
        return active_chunks, embedded_chunks

    async def load_points(
        self,
        principal: Principal,
        course_id: str,
        version_id: str,
    ) -> tuple[SemanticMapPointModel, ...]:
        async with self._database.session(principal) as session:
            points = tuple(
                (
                    await session.scalars(
                        select(SemanticMapPointModel)
                        .where(
                            SemanticMapPointModel.map_version_id == version_id,
                            SemanticMapPointModel.course_id == course_id,
                        )
                        .order_by(
                            SemanticMapPointModel.document_id,
                            SemanticMapPointModel.chunk_id,
                        )
                    )
                ).all()
            )
        return points


__all__ = [
    "REASON_INCOMPLETE_EMBEDDINGS",
    "REASON_MALFORMED_EMBEDDING",
    "REASON_NO_ACTIVE_EMBEDDINGS",
    "REASON_SOURCE_CHANGED",
    "REASON_SOURCE_STATE_INITIALIZATION_REQUIRED",
    "SemanticMapModelSpec",
    "SemanticMapModelUnavailable",
    "SemanticMapNotFound",
    "SemanticMapReadState",
    "SemanticMapRepository",
    "SemanticMapSourceChanged",
    "SourceLoad",
]
