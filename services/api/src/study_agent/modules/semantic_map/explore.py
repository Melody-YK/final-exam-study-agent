"""Principal-scoped read models for Atlas-lite semantic map exploration.

All discovery (search, point detail, query overlays) re-checks the course scope
and the *current* active source set on every call; the published map is only a
coordinate index, never an authorization boundary.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Text, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from study_agent.identity.principal import Principal
from study_agent.infrastructure.db.models import (
    AnswerDependencyModel,
    CourseModel,
    DocumentModel,
    QueryRunModel,
    RetrievalSnapshotModel,
    RevisionChunkModel,
    SemanticMapCurrentModel,
    SemanticMapPointModel,
    SemanticMapVersionModel,
    UserModel,
)
from study_agent.infrastructure.db.session import Database

SEARCH_MAX_QUERY_CHARS = 120
SEARCH_MAX_RESULTS = 200
QUERY_OVERLAY_MAX_CANDIDATES = 64


class SemanticMapSearchError(ValueError):
    """The search request is malformed."""


@dataclass(frozen=True, slots=True)
class SemanticMapSearchMatch:
    chunk_id: str
    revision_id: str
    document_id: str
    document_name: str
    page_ordinal: int
    chunk_ordinal: int
    section_path: tuple[str, ...]
    x: float
    y: float


@dataclass(frozen=True, slots=True)
class SemanticMapSearchResult:
    map_version_id: str
    matches: tuple[SemanticMapSearchMatch, ...]
    total: int
    truncated: bool


@dataclass(frozen=True, slots=True)
class SemanticMapPointDetail:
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
class QueryOverlayRound:
    index: int
    candidate_count: int
    eligible_count: int
    active_index: bool
    retrieval_trace_id: str | None


@dataclass(frozen=True, slots=True)
class QueryOverlayCandidate:
    chunk_id: str
    revision_id: str
    document_id: str
    document_name: str
    x: float | None
    y: float | None
    fusion_rank: int
    round_indexes: tuple[int, ...]
    anchor_source: bool | None
    retrieval_source: bool | None
    cited: bool


@dataclass(frozen=True, slots=True)
class QueryOverlay:
    query_id: str
    query_status: str
    map_version_id: str | None
    rounds: tuple[QueryOverlayRound, ...]
    candidates: tuple[QueryOverlayCandidate, ...]
    missing_candidate_count: int
    provenance_available: bool


class SemanticMapExploreRepository:
    """Read-only exploration queries; every row is re-scoped to the principal."""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def _course(
        self,
        session: AsyncSession,
        principal: Principal,
        course_id: str,
    ) -> CourseModel:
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
        return course

    async def search(
        self,
        principal: Principal,
        course_id: str,
        *,
        query: str,
        document_id: str | None = None,
        section_key: str | None = None,
        limit: int = SEARCH_MAX_RESULTS,
    ) -> SemanticMapSearchResult:
        normalized = " ".join(query.split())
        if not normalized or len(normalized) > SEARCH_MAX_QUERY_CHARS:
            raise SemanticMapSearchError(f"query must be 1..{SEARCH_MAX_QUERY_CHARS} characters")
        limit = max(1, min(limit, SEARCH_MAX_RESULTS))
        async with self._database.session(principal) as session:
            course = await self._course(session, principal, course_id)
            # Current active map version constrains the search result set.
            version = await session.scalar(
                select(SemanticMapVersionModel)
                .join(
                    SemanticMapCurrentModel,
                    and_(
                        SemanticMapCurrentModel.map_version_id == SemanticMapVersionModel.id,
                        SemanticMapCurrentModel.user_id == SemanticMapVersionModel.user_id,
                        SemanticMapCurrentModel.course_id == SemanticMapVersionModel.course_id,
                    ),
                )
                .where(
                    SemanticMapCurrentModel.user_id == course.user_id,
                    SemanticMapCurrentModel.course_id == course.id,
                    SemanticMapVersionModel.status == "active",
                )
            )
            if version is None:
                return SemanticMapSearchResult(
                    map_version_id="", matches=(), total=0, truncated=False
                )
            conditions = [
                DocumentModel.user_id == course.user_id,
                DocumentModel.course_id == course.id,
                DocumentModel.deleted_at.is_(None),
                DocumentModel.corpus_role == "corpus",
                DocumentModel.review_status == "approved",
                DocumentModel.status == "ready",
                DocumentModel.active_revision_id == RevisionChunkModel.revision_id,
                SemanticMapPointModel.map_version_id == version.id,
            ]
            if document_id is not None:
                conditions.append(DocumentModel.id == document_id)
            if section_key:
                conditions.append(
                    cast(SemanticMapPointModel.section_path, Text).ilike(f"%{section_key[:120]}%")
                )
            needle = normalized.casefold()
            conditions.append(
                or_(
                    func.strpos(func.lower(RevisionChunkModel.text), needle) > 0,
                    func.strpos(func.lower(SemanticMapPointModel.document_name), needle) > 0,
                )
            )
            base = (
                select(
                    SemanticMapPointModel,
                    DocumentModel.filename,
                )
                .join(
                    RevisionChunkModel,
                    and_(
                        RevisionChunkModel.id == SemanticMapPointModel.chunk_id,
                        RevisionChunkModel.revision_id == SemanticMapPointModel.revision_id,
                    ),
                )
                .join(
                    DocumentModel,
                    DocumentModel.id == SemanticMapPointModel.document_id,
                )
                .where(*conditions)
            )
            total = int(
                await session.scalar(select(func.count()).select_from(base.subquery())) or 0
            )
            rows = (
                (
                    await session.execute(
                        base.order_by(
                            SemanticMapPointModel.document_id,
                            SemanticMapPointModel.chunk_ordinal,
                            SemanticMapPointModel.chunk_id,
                        ).limit(limit)
                    )
                )
                .tuples()
                .all()
            )
            matches = tuple(
                SemanticMapSearchMatch(
                    chunk_id=point.chunk_id,
                    revision_id=point.revision_id,
                    document_id=point.document_id,
                    document_name=str(filename),
                    page_ordinal=point.page_ordinal,
                    chunk_ordinal=point.chunk_ordinal,
                    section_path=tuple(str(item) for item in point.section_path),
                    x=point.x,
                    y=point.y,
                )
                for point, filename in rows
            )
            return SemanticMapSearchResult(
                map_version_id=version.id,
                matches=matches,
                total=total,
                truncated=total > len(matches),
            )

    async def point_detail(
        self,
        principal: Principal,
        course_id: str,
        *,
        revision_id: str,
        chunk_id: str,
    ) -> SemanticMapPointDetail | None:
        async with self._database.session(principal) as session:
            course = await self._course(session, principal, course_id)
            row = (
                await session.execute(
                    select(SemanticMapPointModel, DocumentModel.filename)
                    .join(
                        DocumentModel,
                        and_(
                            DocumentModel.id == SemanticMapPointModel.document_id,
                            DocumentModel.user_id == course.user_id,
                            DocumentModel.course_id == course.id,
                            DocumentModel.deleted_at.is_(None),
                            DocumentModel.corpus_role == "corpus",
                            DocumentModel.review_status == "approved",
                            DocumentModel.status == "ready",
                            DocumentModel.active_revision_id == SemanticMapPointModel.revision_id,
                        ),
                    )
                    .where(
                        SemanticMapPointModel.chunk_id == chunk_id,
                        SemanticMapPointModel.revision_id == revision_id,
                        SemanticMapPointModel.user_id == course.user_id,
                        SemanticMapPointModel.course_id == course.id,
                    )
                    .limit(1)
                )
            ).first()
            if row is None:
                return None
            point, filename = row
            return SemanticMapPointDetail(
                chunk_id=point.chunk_id,
                revision_id=point.revision_id,
                document_id=point.document_id,
                document_name=str(filename),
                x=point.x,
                y=point.y,
                locator_kind=point.locator_kind,
                page_ordinal=point.page_ordinal,
                chunk_ordinal=point.chunk_ordinal,
                section_path=tuple(str(item) for item in point.section_path),
                excerpt=point.excerpt,
                content_sha256=point.content_sha256,
            )

    async def query_overlay(
        self,
        principal: Principal,
        course_id: str,
        *,
        query_id: str,
    ) -> QueryOverlay | None:
        async with self._database.session(principal) as session:
            course = await self._course(session, principal, course_id)
            query = await session.scalar(
                select(QueryRunModel).where(
                    QueryRunModel.id == query_id,
                    QueryRunModel.course_id == course.id,
                    QueryRunModel.user_id == course.user_id,
                )
            )
            if query is None:
                return None
            snapshot = await session.scalar(
                select(RetrievalSnapshotModel).where(
                    RetrievalSnapshotModel.query_id == query.id,
                    RetrievalSnapshotModel.user_id == course.user_id,
                    RetrievalSnapshotModel.course_id == course.id,
                )
            )
            dependencies = list(
                await session.scalars(
                    select(AnswerDependencyModel).where(
                        AnswerDependencyModel.query_id == query.id,
                        AnswerDependencyModel.user_id == course.user_id,
                        AnswerDependencyModel.course_id == course.id,
                        AnswerDependencyModel.available.is_(True),
                    )
                )
            )
            cited_keys = {
                (item.chunk_id, item.revision_id, item.document_id) for item in dependencies
            }
            rounds = tuple(
                QueryOverlayRound(
                    index=index,
                    candidate_count=max(0, int(round_.get("candidate_count", 0))),
                    eligible_count=max(0, int(round_.get("eligible_count", 0))),
                    active_index=bool(round_.get("active_index", False)),
                    retrieval_trace_id=(
                        None
                        if round_.get("retrieval_trace_id") is None
                        else str(round_["retrieval_trace_id"])
                    ),
                )
                for index, round_ in enumerate(query.retrieval_rounds or [])
            )
            if snapshot is None or not snapshot.evidence_payload:
                return QueryOverlay(
                    query_id=query.id,
                    query_status=query.status,
                    map_version_id=None,
                    rounds=rounds,
                    candidates=(),
                    missing_candidate_count=0,
                    provenance_available=False,
                )
            version = await session.scalar(
                select(SemanticMapVersionModel).where(
                    SemanticMapVersionModel.course_id == course.id,
                    SemanticMapVersionModel.status == "active",
                )
            )
            points_by_key: dict[tuple[str, str, str], SemanticMapPointModel] = {}
            if version is not None:
                point_rows = list(
                    await session.scalars(
                        select(SemanticMapPointModel).where(
                            SemanticMapPointModel.map_version_id == version.id,
                            SemanticMapPointModel.user_id == course.user_id,
                            SemanticMapPointModel.course_id == course.id,
                        )
                    )
                )
                points_by_key = {
                    (point.document_id, point.revision_id, point.chunk_id): point
                    for point in point_rows
                }

            origins = {
                (
                    str(item.get("document_id", "")),
                    str(item.get("revision_id", "")),
                    str(item.get("chunk_id", "")),
                ): item
                for item in snapshot.candidate_round_origins or []
                if item.get("document_id") and item.get("revision_id") and item.get("chunk_id")
            }
            candidates: list[QueryOverlayCandidate] = []
            missing = 0
            for position, payload in enumerate(snapshot.evidence_payload):
                evidence = payload.get("evidence") or {}
                chunk_id = str(evidence.get("chunk_id", ""))
                revision_id = str(evidence.get("revision_id", ""))
                document_id = str(evidence.get("document_id", ""))
                document_name = str(payload.get("document_name", ""))
                candidate_key = (document_id, revision_id, chunk_id)
                origin = origins.get(candidate_key)
                point = points_by_key.get(candidate_key)
                if point is None:
                    missing += 1
                candidates.append(
                    QueryOverlayCandidate(
                        chunk_id=chunk_id,
                        revision_id=revision_id,
                        document_id=document_id,
                        document_name=document_name,
                        x=point.x if point is not None else None,
                        y=point.y if point is not None else None,
                        fusion_rank=(
                            int(origin.get("fusion_rank", position))
                            if origin is not None
                            else position
                        ),
                        round_indexes=tuple(
                            int(index) for index in (origin or {}).get("round_indexes", [])
                        ),
                        anchor_source=(
                            bool(origin.get("anchor_source", False))
                            if origin is not None and "anchor_source" in origin
                            else None
                        ),
                        retrieval_source=(
                            bool(origin.get("retrieval_source", False))
                            if origin is not None and "retrieval_source" in origin
                            else None
                        ),
                        cited=(chunk_id, revision_id, document_id) in cited_keys,
                    )
                )
            candidates.sort(key=lambda item: item.fusion_rank)
            candidates = candidates[:QUERY_OVERLAY_MAX_CANDIDATES]
            return QueryOverlay(
                query_id=query.id,
                query_status=query.status,
                map_version_id=version.id if version is not None else None,
                rounds=rounds,
                candidates=tuple(candidates),
                missing_candidate_count=missing,
                provenance_available=bool(snapshot.candidate_round_origins),
            )


class SemanticMapExploreService:
    def __init__(self, database: Database) -> None:
        self._repository = SemanticMapExploreRepository(database)

    async def search(
        self,
        principal: Principal,
        course_id: str,
        *,
        query: str,
        document_id: str | None = None,
        section_key: str | None = None,
        limit: int = SEARCH_MAX_RESULTS,
    ) -> SemanticMapSearchResult:
        return await self._repository.search(
            principal,
            course_id,
            query=query,
            document_id=document_id,
            section_key=section_key,
            limit=limit,
        )

    async def point_detail(
        self,
        principal: Principal,
        course_id: str,
        *,
        revision_id: str,
        chunk_id: str,
    ) -> SemanticMapPointDetail | None:
        return await self._repository.point_detail(
            principal,
            course_id,
            revision_id=revision_id,
            chunk_id=chunk_id,
        )

    async def query_overlay(
        self,
        principal: Principal,
        course_id: str,
        *,
        query_id: str,
    ) -> QueryOverlay | None:
        return await self._repository.query_overlay(
            principal,
            course_id,
            query_id=query_id,
        )


__all__ = [
    "QUERY_OVERLAY_MAX_CANDIDATES",
    "SEARCH_MAX_QUERY_CHARS",
    "SEARCH_MAX_RESULTS",
    "QueryOverlay",
    "QueryOverlayCandidate",
    "QueryOverlayRound",
    "SemanticMapExploreRepository",
    "SemanticMapExploreService",
    "SemanticMapPointDetail",
    "SemanticMapSearchError",
    "SemanticMapSearchMatch",
    "SemanticMapSearchResult",
]
