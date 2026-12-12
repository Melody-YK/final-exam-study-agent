"""Read-only API for published course semantic maps plus idempotent rebuild requests."""

from typing import cast

from fastapi import APIRouter, Request, status

from study_agent.api.errors import ApiProblem, ProblemCode
from study_agent.api.schemas.semantic_map import (
    SemanticMapBuildResponse,
    SemanticMapResponse,
)
from study_agent.api.schemas.semantic_map_explore import (
    QueryOverlayCandidateResponse,
    QueryOverlayResponse,
    QueryOverlayRoundResponse,
    SemanticMapPointDetailResponse,
    SemanticMapSearchMatchResponse,
    SemanticMapSearchRequest,
    SemanticMapSearchResponse,
)
from study_agent.config import Settings
from study_agent.identity.principal import Principal
from study_agent.identity.session import get_request_principal
from study_agent.infrastructure.db.session import Database
from study_agent.modules.semantic_map import (
    SemanticMapNotFound,
    SemanticMapRepository,
    SemanticMapService,
)
from study_agent.modules.semantic_map.explore import (
    SemanticMapExploreService,
    SemanticMapSearchError,
)
from study_agent.modules.semantic_map.jobs import (
    SemanticMapJobNotClaimable,
    SemanticMapJobRepository,
    build_status_summary,
)

router = APIRouter(prefix="/api/v1", tags=["semantic-map"])


async def _principal(request: Request) -> Principal:
    return await get_request_principal(request)


def _service(request: Request) -> SemanticMapService:
    return SemanticMapService(
        SemanticMapRepository(cast(Database, request.app.state.database)),
    )


def _jobs(request: Request) -> SemanticMapJobRepository:
    settings = cast(Settings, request.app.state.settings)
    return SemanticMapJobRepository(
        cast(Database, request.app.state.database),
        runner_id="semantic-map-api",
        lease_seconds=settings.semantic_map_runner_lease_seconds,
        max_attempts=settings.semantic_map_build_max_attempts,
    )


@router.get(
    "/courses/{course_id}/semantic-map",
    response_model=SemanticMapResponse,
)
async def get_course_semantic_map(
    course_id: str,
    request: Request,
) -> SemanticMapResponse:
    principal = await _principal(request)
    try:
        semantic_map = await _service(request).get_course_map(principal, course_id)
        job = await _jobs(request).latest_for_course(principal, course_id)
    except SemanticMapNotFound as exc:
        raise ApiProblem(
            status=404,
            code=ProblemCode.RESOURCE_NOT_FOUND,
            title="课程不存在",
        ) from exc
    response = SemanticMapResponse.model_validate(semantic_map)
    summary = build_status_summary(job)
    if summary is not None:
        response.build = SemanticMapBuildResponse.model_validate(summary)
    return response


@router.post(
    "/courses/{course_id}/semantic-map/rebuild",
    response_model=SemanticMapBuildResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_course_semantic_map_rebuild(
    course_id: str,
    request: Request,
) -> SemanticMapBuildResponse:
    """Idempotently enqueue a rebuild for the course's current source generation."""

    principal = await _principal(request)
    try:
        job = await _jobs(request).request_rebuild(principal, course_id)
    except LookupError as exc:
        raise ApiProblem(
            status=404,
            code=ProblemCode.RESOURCE_NOT_FOUND,
            title="课程不存在",
        ) from exc
    except SemanticMapJobNotClaimable as exc:
        raise ApiProblem(
            status=409,
            code=ProblemCode.STATE_CONFLICT,
            title="语义地图资料源尚未初始化",
        ) from exc
    summary = build_status_summary(job)
    if summary is None:  # pragma: no cover - enqueue always returns a job
        raise ApiProblem(
            status=500,
            code=ProblemCode.STATE_CONFLICT,
            title="无法创建语义地图任务",
        )
    return SemanticMapBuildResponse.model_validate(summary)


def _explore(request: Request) -> SemanticMapExploreService:
    return SemanticMapExploreService(cast(Database, request.app.state.database))


@router.post(
    "/courses/{course_id}/semantic-map/search",
    response_model=SemanticMapSearchResponse,
)
async def search_course_semantic_map(
    course_id: str,
    payload: SemanticMapSearchRequest,
    request: Request,
) -> SemanticMapSearchResponse:
    """Exact, principal-scoped text search over the current map's chunks."""

    try:
        result = await _explore(request).search(
            await _principal(request),
            course_id,
            query=payload.query,
            document_id=payload.document_id,
            section_key=payload.section,
            limit=payload.limit,
        )
    except LookupError as exc:
        raise ApiProblem(
            status=404,
            code=ProblemCode.RESOURCE_NOT_FOUND,
            title="课程不存在",
        ) from exc
    except SemanticMapSearchError as exc:
        raise ApiProblem(
            status=422,
            code=ProblemCode.INVALID_REQUEST,
            title="搜索条件无效",
        ) from exc
    return SemanticMapSearchResponse(
        map_version_id=result.map_version_id,
        matches=[
            SemanticMapSearchMatchResponse.model_validate(match, from_attributes=True)
            for match in result.matches
        ],
        total=result.total,
        truncated=result.truncated,
    )


@router.get(
    "/courses/{course_id}/semantic-map/points/{revision_id}/{chunk_id}",
    response_model=SemanticMapPointDetailResponse,
)
async def get_course_semantic_map_point(
    course_id: str,
    revision_id: str,
    chunk_id: str,
    request: Request,
) -> SemanticMapPointDetailResponse:
    """Authorized point detail; the point must belong to the current active source."""

    detail = await _explore(request).point_detail(
        await _principal(request),
        course_id,
        revision_id=revision_id,
        chunk_id=chunk_id,
    )
    if detail is None:
        raise ApiProblem(
            status=404,
            code=ProblemCode.RESOURCE_NOT_FOUND,
            title="内容块不存在或已失效",
        )
    return SemanticMapPointDetailResponse(
        chunk_id=detail.chunk_id,
        revision_id=detail.revision_id,
        document_id=detail.document_id,
        document_name=detail.document_name,
        x=detail.x,
        y=detail.y,
        locator_kind=detail.locator_kind,
        page_ordinal=detail.page_ordinal,
        chunk_ordinal=detail.chunk_ordinal,
        section_path=list(detail.section_path),
        excerpt=detail.excerpt,
    )


@router.get(
    "/courses/{course_id}/semantic-map/query-overlays/{query_id}",
    response_model=QueryOverlayResponse,
)
async def get_course_semantic_map_query_overlay(
    course_id: str,
    query_id: str,
    request: Request,
) -> QueryOverlayResponse:
    """Read-only retrieval overlay: final fused candidates plus cited evidence."""

    overlay = await _explore(request).query_overlay(
        await _principal(request),
        course_id,
        query_id=query_id,
    )
    if overlay is None:
        raise ApiProblem(
            status=404,
            code=ProblemCode.RESOURCE_NOT_FOUND,
            title="问答不存在",
        )
    return QueryOverlayResponse(
        query_id=overlay.query_id,
        query_status=overlay.query_status,
        map_version_id=overlay.map_version_id,
        rounds=[
            QueryOverlayRoundResponse(
                index=round_.index,
                candidate_count=round_.candidate_count,
                eligible_count=round_.eligible_count,
                active_index=round_.active_index,
                retrieval_trace_id=round_.retrieval_trace_id,
            )
            for round_ in overlay.rounds
        ],
        candidates=[
            QueryOverlayCandidateResponse(
                chunk_id=candidate.chunk_id,
                revision_id=candidate.revision_id,
                document_id=candidate.document_id,
                document_name=candidate.document_name,
                x=candidate.x,
                y=candidate.y,
                fusion_rank=candidate.fusion_rank,
                round_indexes=list(candidate.round_indexes),
                anchor_source=candidate.anchor_source,
                retrieval_source=candidate.retrieval_source,
                cited=candidate.cited,
            )
            for candidate in overlay.candidates
        ],
        missing_candidate_count=overlay.missing_candidate_count,
        provenance_available=overlay.provenance_available,
    )


__all__ = ["router"]
