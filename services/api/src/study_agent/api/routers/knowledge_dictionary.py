"""Read and generation APIs for versioned course knowledge dictionary entries."""

from typing import Annotated, cast

from fastapi import APIRouter, Query, Request, status

from study_agent.api.errors import ApiProblem, ProblemCode
from study_agent.api.schemas.knowledge_dictionary import (
    DictionaryEntryResponse,
    DictionaryJobCreateRequest,
    DictionaryJobResponse,
    DictionaryVersionListResponse,
)
from study_agent.config import Settings
from study_agent.identity.principal import Principal
from study_agent.identity.session import get_request_principal
from study_agent.infrastructure.db.session import Database
from study_agent.modules.knowledge_dictionary.jobs import (
    KnowledgeDictionaryJobRepository,
    graph_source_fingerprint,
    job_status,
)
from study_agent.modules.knowledge_dictionary.service import (
    KnowledgeDictionaryNotFound,
    KnowledgeDictionaryService,
)
from study_agent.modules.knowledge_graph import KnowledgeGraphService
from study_agent.modules.retrieval.tokenizer import ChineseTokenizer
from study_agent.providers.errors import ProviderError
from study_agent.providers.factory import ProviderRegistry
from study_agent.providers.protocols import JsonCompletionProvider

router = APIRouter(prefix="/api/v1", tags=["knowledge-dictionary"])


async def _principal(request: Request) -> Principal:
    return await get_request_principal(request)


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _database(request: Request) -> Database:
    return cast(Database, request.app.state.database)


def _dictionary_service(request: Request) -> KnowledgeDictionaryService:
    return KnowledgeDictionaryService(_database(request))


def _graph_service(request: Request) -> KnowledgeGraphService:
    settings = _settings(request)
    return KnowledgeGraphService(
        _database(request),
        ChineseTokenizer(settings.course_terms),
    )


def _job_repository(request: Request) -> KnowledgeDictionaryJobRepository:
    settings = _settings(request)
    return KnowledgeDictionaryJobRepository(
        _database(request),
        runner_id=f"knowledge-dictionary-api:{id(_database(request))}",
        lease_seconds=settings.knowledge_dictionary_runner_lease_seconds,
        max_attempts=settings.knowledge_dictionary_build_max_attempts,
    )


@router.get(
    "/courses/{course_id}/knowledge-dictionary/entries/{concept_key}",
    response_model=DictionaryEntryResponse,
)
async def get_dictionary_entry(
    course_id: str,
    concept_key: str,
    request: Request,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> DictionaryEntryResponse:
    try:
        entry = await _dictionary_service(request).get_entry(
            await _principal(request),
            course_id,
            concept_key,
            version=version,
        )
    except KnowledgeDictionaryNotFound as exc:
        raise ApiProblem(
            status=404,
            code=ProblemCode.KNOWLEDGE_DICTIONARY_ENTRY_NOT_GENERATED,
            title="词典条目尚未生成",
        ) from exc
    return DictionaryEntryResponse.model_validate(entry)


@router.get(
    "/courses/{course_id}/knowledge-dictionary/entries/{concept_key}/versions",
    response_model=DictionaryVersionListResponse,
)
async def list_dictionary_versions(
    course_id: str,
    concept_key: str,
    request: Request,
) -> DictionaryVersionListResponse:
    try:
        versions = await _dictionary_service(request).list_versions(
            await _principal(request),
            course_id,
            concept_key,
        )
    except KnowledgeDictionaryNotFound as exc:
        raise ApiProblem(
            status=404,
            code=ProblemCode.KNOWLEDGE_DICTIONARY_ENTRY_NOT_GENERATED,
            title="词典条目尚未生成",
        ) from exc
    return DictionaryVersionListResponse.model_validate(
        {"concept_key": concept_key, "versions": versions}
    )


@router.post(
    "/courses/{course_id}/knowledge-dictionary/jobs",
    response_model=DictionaryJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_dictionary_job(
    course_id: str,
    body: DictionaryJobCreateRequest,
    request: Request,
) -> DictionaryJobResponse:
    settings = _settings(request)
    if not settings.knowledge_dictionary_generation_enabled:
        raise ApiProblem(
            status=403,
            code=ProblemCode.KNOWLEDGE_DICTIONARY_GENERATION_DISABLED,
            title="词典补全未启用",
        )
    registry = cast(ProviderRegistry, request.app.state.provider_registry)
    try:
        provider = registry.chat()
    except ProviderError as exc:
        raise ApiProblem(
            status=503,
            code=ProblemCode.PROVIDER_NOT_CONFIGURED,
            title="模型提供方不可用",
            retryable=exc.retryable,
        ) from exc
    if not isinstance(provider, JsonCompletionProvider):
        raise ApiProblem(
            status=503,
            code=ProblemCode.PROVIDER_NOT_CONFIGURED,
            title="模型提供方不支持结构化输出",
        )

    principal = await _principal(request)
    graph = await _graph_service(request).get_course_graph(
        principal,
        course_id,
        node_limit=100,
        edge_limit=300,
    )
    concept_keys = {node.id for node in graph.nodes if node.kind.value == "concept"}
    requested = tuple(body.concept_keys) if body.concept_keys else tuple(sorted(concept_keys))
    unknown = set(requested) - concept_keys
    if unknown:
        raise ApiProblem(
            status=422,
            code=ProblemCode.INVALID_REQUEST,
            title="请求包含当前课程图谱之外的概念",
            detail=f"未知概念数: {len(unknown)}",
        )
    if len(requested) > settings.knowledge_dictionary_max_concepts_per_job:
        raise ApiProblem(
            status=422,
            code=ProblemCode.INVALID_REQUEST,
            title="单次词典补全概念数超过上限",
        )
    try:
        job = await _job_repository(request).request(
            principal,
            course_id,
            concept_keys=requested,
            max_concepts=settings.knowledge_dictionary_max_concepts_per_job,
            source_fingerprint=graph_source_fingerprint(graph),
        )
    except KnowledgeDictionaryNotFound as exc:
        raise ApiProblem(
            status=404,
            code=ProblemCode.RESOURCE_NOT_FOUND,
            title="课程不存在",
        ) from exc
    summary = job_status(job, runner_enabled=settings.knowledge_dictionary_runner_enabled)
    if summary is None:
        raise ApiProblem(
            status=500,
            code=ProblemCode.STATE_CONFLICT,
            title="词典任务创建失败",
        )
    return DictionaryJobResponse.model_validate(summary)


@router.get(
    "/courses/{course_id}/knowledge-dictionary/jobs/latest",
    response_model=DictionaryJobResponse | None,
)
async def get_latest_dictionary_job(
    course_id: str,
    request: Request,
) -> DictionaryJobResponse | None:
    job = await _job_repository(request).latest_for_course(
        await _principal(request),
        course_id,
    )
    summary = job_status(
        job,
        runner_enabled=_settings(request).knowledge_dictionary_runner_enabled,
    )
    return None if summary is None else DictionaryJobResponse.model_validate(summary)


@router.get(
    "/courses/{course_id}/knowledge-dictionary/jobs/{job_id}",
    response_model=DictionaryJobResponse,
)
async def get_dictionary_job(
    course_id: str,
    job_id: str,
    request: Request,
) -> DictionaryJobResponse:
    job = await _job_repository(request).get_for_principal(
        await _principal(request),
        course_id,
        job_id,
    )
    summary = job_status(
        job,
        runner_enabled=_settings(request).knowledge_dictionary_runner_enabled,
    )
    if summary is None:
        raise ApiProblem(
            status=404,
            code=ProblemCode.KNOWLEDGE_DICTIONARY_JOB_NOT_FOUND,
            title="词典任务不存在",
        )
    return DictionaryJobResponse.model_validate(summary)


__all__ = ["router"]
