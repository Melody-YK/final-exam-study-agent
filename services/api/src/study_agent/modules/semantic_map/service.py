"""Build, publish, and read semantic map projections without changing retrieval."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from study_agent.identity.principal import Principal
from study_agent.infrastructure.db.models import SemanticMapPointModel, SemanticMapVersionModel
from study_agent.modules.semantic_map.fingerprint import ActiveEmbeddingSnapshot
from study_agent.modules.semantic_map.projection import ProjectionResult, project_embeddings
from study_agent.modules.semantic_map.repository import (
    REASON_INCOMPLETE_EMBEDDINGS,
    REASON_MAP_NOT_BUILT,
    REASON_SOURCE_CHANGED,
    REASON_SOURCE_STATE_INITIALIZATION_REQUIRED,
    SemanticMapModelSpec,
    SemanticMapRepository,
    SemanticMapSourceChanged,
)

MAX_EXCERPT_CHARS = 240


class SemanticMapStatus(StrEnum):
    NOT_READY = "not_ready"
    BUILDING = "building"
    READY = "ready"
    STALE = "stale"


class SemanticMapBuildUnavailable(RuntimeError):
    """The course source cannot currently produce a complete map."""


@dataclass(frozen=True, slots=True)
class SemanticMapPoint:
    chunk_id: str
    revision_id: str
    document_id: str
    document_name: str
    x: float
    y: float
    locator_kind: str
    page_ordinal: int
    chunk_ordinal: int
    section_path: tuple[str, ...]
    excerpt: str
    content_sha256: str


@dataclass(frozen=True, slots=True)
class SemanticMap:
    course_id: str
    status: SemanticMapStatus
    version_id: str | None
    source_fingerprint: str | None
    point_count: int
    bounds: dict[str, float] | None
    algorithm: str | None
    algorithm_version: str | None
    parameters: dict[str, object]
    random_seed: int | None
    embedding_model_id: str | None
    embedding_provider: str | None
    embedding_model: str | None
    dimensions: int | None
    points: tuple[SemanticMapPoint, ...]
    reason_code: str | None = None


class SemanticMapService:
    def __init__(self, repository: SemanticMapRepository) -> None:
        self._repository = repository

    async def build_course_map(
        self,
        principal: Principal,
        course_id: str,
        *,
        model: SemanticMapModelSpec,
    ) -> SemanticMap:
        source = await self._repository.load_source(principal, course_id, model=model)
        if not source.complete:
            raise SemanticMapBuildUnavailable(source.reason_code or REASON_INCOMPLETE_EMBEDDINGS)
        snapshot = source.snapshot
        source_generation = await self._repository.ensure_source_generation(principal, course_id)
        projection = project_embeddings([item.vector for item in snapshot.embeddings])
        version = await self._repository.create_building_version(
            principal,
            snapshot,
            source_generation=source_generation,
            algorithm=projection.algorithm,
            algorithm_version=projection.algorithm_version,
            parameters=projection.parameters,
            random_seed=projection.random_seed,
            bounds=projection.bounds,
        )
        try:
            points = _point_models(version.id, snapshot, projection)
            await self._repository.save_points(principal, version, points)
            published = await self._repository.publish(
                principal,
                version.id,
                snapshot,
                model=model,
            )
            if published.status != "active":
                raise SemanticMapSourceChanged
        except SemanticMapSourceChanged:
            raise
        except Exception:
            await self._repository.mark_failed(principal, version.id, "PROJECTION_BUILD_FAILED")
            raise
        return await self.get_course_map(principal, course_id, model=model)

    async def get_course_map(
        self,
        principal: Principal,
        course_id: str,
        *,
        model: SemanticMapModelSpec | None = None,
    ) -> SemanticMap:
        """Read the published map using metadata and aggregates only.

        This path never selects embedding vectors, chunk text, or recomputes the
        full source fingerprint; freshness comes from the source generation plus
        two aggregate coverage counts.
        """

        state = await self._repository.read_current_state(principal, course_id)
        version = state.version
        if version is None:
            return _empty_map(
                course_id,
                SemanticMapStatus.NOT_READY,
                REASON_SOURCE_STATE_INITIALIZATION_REQUIRED
                if state.source_generation is None
                else REASON_MAP_NOT_BUILT,
            )
        if not state.version_is_current:
            if version.status == "building":
                return SemanticMap(
                    course_id=course_id,
                    status=SemanticMapStatus.BUILDING,
                    version_id=version.id,
                    source_fingerprint=None,
                    point_count=0,
                    bounds=None,
                    algorithm=version.algorithm,
                    algorithm_version=version.algorithm_version,
                    parameters={},
                    random_seed=version.random_seed,
                    embedding_model_id=version.embedding_model_id,
                    embedding_provider=version.provider_alias,
                    embedding_model=version.model_name,
                    dimensions=version.dimensions,
                    points=(),
                    reason_code=None,
                )
            # The newest attempt is stale/failed and no map is published.
            return _stale(
                course_id,
                version,
                version.failure_code or REASON_SOURCE_CHANGED,
            )
        if state.source_generation is None:
            return _stale(
                course_id,
                version,
                REASON_SOURCE_STATE_INITIALIZATION_REQUIRED,
            )
        if version.source_generation != state.source_generation:
            return _stale(course_id, version, REASON_SOURCE_CHANGED)
        if not state.source_complete:
            return _stale(course_id, version, REASON_INCOMPLETE_EMBEDDINGS)
        if state.stored_point_count != version.point_count:
            return _stale(course_id, version, REASON_SOURCE_CHANGED)
        points = await self._repository.load_points(principal, course_id, version.id)
        return SemanticMap(
            course_id=course_id,
            status=SemanticMapStatus.READY,
            version_id=version.id,
            source_fingerprint=version.source_fingerprint,
            point_count=version.point_count,
            bounds={str(key): float(value) for key, value in version.bounds.items()},
            algorithm=version.algorithm,
            algorithm_version=version.algorithm_version,
            parameters=dict(version.parameters),
            random_seed=version.random_seed,
            embedding_model_id=version.embedding_model_id,
            embedding_provider=version.provider_alias,
            embedding_model=version.model_name,
            dimensions=version.dimensions,
            points=tuple(_point_from_model(item) for item in points),
            reason_code=None,
        )


def _point_models(
    version_id: str,
    snapshot: ActiveEmbeddingSnapshot,
    projection: ProjectionResult,
) -> tuple[SemanticMapPointModel, ...]:
    if len(snapshot.embeddings) != len(projection.coordinates):
        raise ValueError("projection coordinate count does not match the source")
    return tuple(
        SemanticMapPointModel(
            map_version_id=version_id,
            user_id=snapshot.user_id,
            course_id=snapshot.course_id,
            document_id=item.document_id,
            revision_id=item.revision_id,
            chunk_id=item.chunk_id,
            x=coordinate[0],
            y=coordinate[1],
            document_name=item.document_name,
            excerpt=_excerpt(item.text),
            locator_kind=item.locator_kind,
            page_ordinal=item.page_ordinal,
            chunk_ordinal=item.chunk_ordinal,
            section_path=list(item.section_path),
            content_sha256=item.content_sha256,
        )
        for item, coordinate in zip(snapshot.embeddings, projection.coordinates, strict=True)
    )


def _point_from_model(model: SemanticMapPointModel) -> SemanticMapPoint:
    return SemanticMapPoint(
        chunk_id=model.chunk_id,
        revision_id=model.revision_id,
        document_id=model.document_id,
        document_name=model.document_name,
        x=model.x,
        y=model.y,
        locator_kind=model.locator_kind,
        page_ordinal=model.page_ordinal,
        chunk_ordinal=model.chunk_ordinal,
        section_path=tuple(str(item) for item in model.section_path),
        excerpt=model.excerpt,
        content_sha256=model.content_sha256,
    )


def _excerpt(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text).strip()
    if not normalized:
        return "[空白内容]"
    if len(normalized) <= MAX_EXCERPT_CHARS:
        return normalized
    return f"{normalized[: MAX_EXCERPT_CHARS - 1].rstrip()}…"


def _stale(course_id: str, version: SemanticMapVersionModel, reason_code: str) -> SemanticMap:
    return SemanticMap(
        course_id=course_id,
        status=SemanticMapStatus.STALE,
        version_id=version.id,
        source_fingerprint=None,
        point_count=0,
        bounds=None,
        algorithm=version.algorithm,
        algorithm_version=version.algorithm_version,
        parameters={},
        random_seed=version.random_seed,
        embedding_model_id=version.embedding_model_id,
        embedding_provider=version.provider_alias,
        embedding_model=version.model_name,
        dimensions=version.dimensions,
        points=(),
        reason_code=reason_code,
    )


def _empty_map(
    course_id: str,
    status: SemanticMapStatus,
    reason_code: str | None = None,
) -> SemanticMap:
    return SemanticMap(
        course_id=course_id,
        status=status,
        version_id=None,
        source_fingerprint=None,
        point_count=0,
        bounds=None,
        algorithm=None,
        algorithm_version=None,
        parameters={},
        random_seed=None,
        embedding_model_id=None,
        embedding_provider=None,
        embedding_model=None,
        dimensions=None,
        points=(),
        reason_code=reason_code,
    )


__all__ = [
    "MAX_EXCERPT_CHARS",
    "SemanticMap",
    "SemanticMapBuildUnavailable",
    "SemanticMapPoint",
    "SemanticMapService",
    "SemanticMapStatus",
]
