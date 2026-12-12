from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select

from services.api.tests.integration.test_semantic_map import _principal, _seed_course
from study_agent.config import AppMode, Settings
from study_agent.identity.principal import LocalPrincipalProvider
from study_agent.infrastructure.db.migrations import upgrade_database
from study_agent.infrastructure.db.models import (
    ConversationModel,
    DocumentModel,
    QueryRunModel,
    RetrievalSnapshotModel,
    SemanticMapPointModel,
)
from study_agent.infrastructure.db.session import Database
from study_agent.main import create_app
from study_agent.modules.semantic_map import SemanticMapRepository, SemanticMapService
from study_agent.modules.semantic_map.explore import SemanticMapExploreService

pytestmark = pytest.mark.integration


def _settings(database_url: str, root: Path) -> Settings:
    return Settings(
        app_mode=AppMode.TEST,
        database_url=SecretStr(database_url),
        local_storage_root=root,
        lexical_index_root=root / "lexical",
    )


async def _published_course(database: Database, subject: str) -> tuple[str, list[str], str]:
    owner = _principal(subject)
    course_id, model, chunk_ids = await _seed_course(database, owner)
    await SemanticMapService(SemanticMapRepository(database)).build_course_map(
        owner, course_id, model=model
    )
    return course_id, list(chunk_ids), model.id


async def test_search_finds_chunks_inside_current_map(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    try:
        course_id, chunk_ids, _ = await _published_course(database, "local-user")
        service = SemanticMapExploreService(database)
        result = await service.search(_principal("local-user"), course_id, query="virtual memory")
        assert result.total >= 1
        assert result.truncated is False
        assert result.matches[0].chunk_id == chunk_ids[0]
        assert result.map_version_id

        miss = await service.search(_principal("local-user"), course_id, query="quantum")
        assert miss.total == 0
        assert miss.matches == ()
    finally:
        await database.dispose()


async def test_section_filter_and_overlay_provenance_are_safe(
    test_database_url: str, tmp_path: Path
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("local-user")
    try:
        course_id, _, chunk_ids = await _published_course(database, "local-user")
        query_id = str(uuid4())
        conversation_id = str(uuid4())
        async with database.session(owner) as session:
            document = await session.scalar(
                select(DocumentModel).where(DocumentModel.course_id == course_id)
            )
            assert document is not None
            assert document.active_revision_id is not None
            session.add(
                ConversationModel(
                    id=conversation_id,
                    user_id=document.user_id,
                    course_id=course_id,
                    conversation_type="course_qa",
                    title="测试会话",
                )
            )
            await session.flush()
            session.add(
                QueryRunModel(
                    id=query_id,
                    user_id=document.user_id,
                    course_id=course_id,
                    conversation_id=conversation_id,
                    question="可见问题",
                    question_sha256="a" * 64,
                    retrieval_rounds=[
                        {
                            "query": "PRIVATE RETRIEVAL QUERY MUST NOT LEAK",
                            "active_index": True,
                            "candidate_count": 1,
                            "eligible_count": 1,
                            "retrieval_trace_id": "trace-round-1",
                            "active_lexical_index_id": None,
                        }
                    ],
                    status="answered",
                    answer_schema_version="1.0",
                    answer_markdown="",
                    claims=[],
                    citations=[],
                    usage={},
                    trace_id="trace-query",
                    event_sequence=0,
                )
            )
            await session.flush()
            session.add(
                RetrievalSnapshotModel(
                    id=str(uuid4()),
                    query_id=query_id,
                    user_id=document.user_id,
                    course_id=course_id,
                    retrieval_trace_id=None,
                    active_lexical_index_id=None,
                    active_revision_ids=[document.active_revision_id],
                    document_epochs={document.id: 0},
                    evidence_payload=[
                        {
                            "evidence": {
                                "chunk_id": chunk_ids[0],
                                "revision_id": document.active_revision_id,
                                "document_id": document.id,
                            },
                            "document_name": document.filename,
                        }
                    ],
                    candidate_round_origins=[
                        {
                            "chunk_id": chunk_ids[0],
                            "revision_id": document.active_revision_id,
                            "document_id": document.id,
                            "fusion_rank": 0,
                            "round_indexes": [0],
                            "anchor_source": True,
                        }
                    ],
                    candidate_count=1,
                )
            )

        service = SemanticMapExploreService(database)
        section_result = await service.search(
            owner,
            course_id,
            query="virtual memory",
            section_key="测试",
        )
        assert section_result.total == 1
        assert section_result.matches[0].section_path == ("测试",)
        async with database.session(owner) as session:
            map_point = await session.scalar(
                select(SemanticMapPointModel).where(
                    SemanticMapPointModel.course_id == course_id,
                    SemanticMapPointModel.chunk_id == section_result.matches[0].chunk_id,
                )
            )
            assert map_point is not None

        app = create_app(
            settings=_settings(test_database_url, tmp_path),
            database=database,
            storage=None,
            principal_provider=LocalPrincipalProvider(),
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            response = await client.get(
                f"/api/v1/courses/{course_id}/semantic-map/query-overlays/{query_id}"
            )
        assert response.status_code == 200
        body = response.json()
        assert "PRIVATE RETRIEVAL QUERY MUST NOT LEAK" not in response.text
        assert body["rounds"] == [
            {
                "index": 0,
                "candidate_count": 1,
                "eligible_count": 1,
                "active_index": True,
                "retrieval_trace_id": "trace-round-1",
            }
        ]
        assert body["candidates"][0]["anchor_source"] is True
        assert body["provenance_available"] is True
    finally:
        await database.dispose()


async def test_search_requires_scope_and_valid_query(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    try:
        course_id, _, _ = await _published_course(database, "local-user")
        service = SemanticMapExploreService(database)
        with pytest.raises(LookupError):
            await service.search(_principal("outsider"), course_id, query="virtual memory")
        with pytest.raises(ValueError):
            await service.search(_principal("local-user"), course_id, query="   ")
    finally:
        await database.dispose()


async def test_point_detail_fails_closed_when_source_is_replaced(test_database_url: str) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    from sqlalchemy import update

    from study_agent.infrastructure.db.models import DocumentModel

    try:
        owner = _principal("local-user")
        course_id, chunk_ids, _ = await _published_course(database, "local-user")
        service = SemanticMapExploreService(database)
        detail = await service.point_detail(
            owner,
            course_id,
            revision_id=(await _active_revision(database, course_id)),
            chunk_id=chunk_ids[0],
        )
        assert detail is not None
        assert detail.chunk_id == chunk_ids[0]

        # Retire the document from the active source set; detail must disappear.
        async with database.session(owner) as session:
            await session.execute(
                update(DocumentModel)
                .where(DocumentModel.course_id == course_id)
                .values(status="parsed_index_blocked")
            )
        detail_after = await service.point_detail(
            owner,
            course_id,
            revision_id=(await _active_revision(database, course_id)),
            chunk_id=chunk_ids[0],
        )
        assert detail_after is None
    finally:
        await database.dispose()


async def _active_revision(database: Database, course_id: str) -> str:
    from sqlalchemy import select

    from study_agent.infrastructure.db.models import DocumentModel

    async with database.session(_principal("local-user")) as session:
        value = await session.scalar(
            select(DocumentModel.active_revision_id).where(DocumentModel.course_id == course_id)
        )
    assert value is not None
    return value


async def test_explore_api_endpoints_authorize_and_serve(
    test_database_url: str, tmp_path: Path
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    try:
        course_id, chunk_ids, _ = await _published_course(database, "local-user")
        revision_id = await _active_revision(database, course_id)
        app = create_app(
            settings=_settings(test_database_url, tmp_path),
            database=database,
            storage=None,
            principal_provider=LocalPrincipalProvider(),
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            search = await client.post(
                f"/api/v1/courses/{course_id}/semantic-map/search",
                json={"query": "virtual memory"},
            )
            blank = await client.post(
                f"/api/v1/courses/{course_id}/semantic-map/search",
                json={"query": "   "},
            )
            detail = await client.get(
                f"/api/v1/courses/{course_id}/semantic-map/points/{revision_id}/{chunk_ids[0]}"
            )
            missing_point = await client.get(
                f"/api/v1/courses/{course_id}/semantic-map/points/{revision_id}/nope"
            )
            overlay = await client.get(
                f"/api/v1/courses/{course_id}/semantic-map/query-overlays/{uuid4()}"
            )

        assert search.status_code == 200
        assert search.json()["total"] >= 1
        assert blank.status_code == 422
        assert detail.status_code == 200
        assert detail.json()["chunk_id"] == chunk_ids[0]
        assert missing_point.status_code == 404
        assert overlay.status_code == 404
    finally:
        await database.dispose()
