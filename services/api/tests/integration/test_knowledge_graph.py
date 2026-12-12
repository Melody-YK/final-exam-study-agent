from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from services.api.tests.integration.retrieval_helpers import seed_document_revision
from study_agent.config import AppMode, Settings
from study_agent.identity.principal import AuthenticationMethod, Principal
from study_agent.infrastructure.db.migrations import upgrade_database
from study_agent.infrastructure.db.models import DocumentModel
from study_agent.infrastructure.db.session import Database
from study_agent.main import create_app
from study_agent.modules.courses.repository import CourseRepository
from study_agent.modules.knowledge_graph import (
    KnowledgeGraphEdgeKind,
    KnowledgeGraphNodeKind,
    KnowledgeGraphService,
)
from study_agent.modules.retrieval.tokenizer import ChineseTokenizer
from study_agent.providers.factory import ProviderRegistry
from study_agent.storage.local import LocalStorage


class StaticPrincipalProvider:
    def __init__(self, principal: Principal) -> None:
        self._principal = principal

    def resolve(self, client_host: str) -> Principal:
        del client_host
        return self._principal


def _settings(database_url: str, root: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_mode=AppMode.TEST,
        database_url=SecretStr(database_url),
        local_storage_root=root,
        lexical_index_root=root / "lexical",
        course_terms=("进程", "调度"),
    )


def _provider_registry_without_upstream() -> ProviderRegistry:
    return ProviderRegistry(
        embedding_provider=None,
        chat_provider=None,
        http_client=None,
        owns_http_client=False,
    )


async def _seed_graph_sources(
    database: Database,
    principal: Principal,
) -> tuple[str, tuple[str, str]]:
    course = await CourseRepository(database).create(principal, "操作系统")
    async with database.session(principal) as session:
        first = await seed_document_revision(
            session,
            user_id=course.user_id,
            course_id=course.id,
            text_chunks=(
                "进程 调度 进程 CPU",
                "进程 调度",
            ),
            active=True,
            preview=False,
        )
        second = await seed_document_revision(
            session,
            user_id=course.user_id,
            course_id=course.id,
            text_chunks=("进程 同步 调度",),
            active=True,
            preview=False,
        )
        inactive = await seed_document_revision(
            session,
            user_id=course.user_id,
            course_id=course.id,
            text_chunks=("进程 调度 不应出现",),
            active=False,
            preview=False,
        )
        first_document = await session.get(DocumentModel, first.document_id)
        second_document = await session.get(DocumentModel, second.document_id)
        inactive_document = await session.get(DocumentModel, inactive.document_id)
        assert first_document is not None
        assert second_document is not None
        assert inactive_document is not None
        first_document.filename = "01-process.pdf"
        second_document.filename = "02-synchronization.pdf"
        inactive_document.filename = "00-inactive.pdf"
    return course.id, (first.document_id, second.document_id)


@pytest.mark.integration
async def test_knowledge_graph_is_traceable_bounded_and_deterministic(
    test_database_url: str,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="knowledge-graph-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course_id, document_ids = await _seed_graph_sources(database, principal)
    service = KnowledgeGraphService(
        database,
        ChineseTokenizer(course_terms=("进程", "调度")),
    )
    try:
        graph = await service.get_course_graph(
            principal,
            course_id,
            node_limit=10,
            edge_limit=20,
        )
        repeated = await service.get_course_graph(
            principal,
            course_id,
            node_limit=10,
            edge_limit=20,
        )

        assert graph == repeated
        assert graph.active_document_count == 2
        assert graph.included_document_count == 2
        assert graph.source_chunk_count == 3
        assert graph.truncated is False
        assert graph.nodes[0].kind is KnowledgeGraphNodeKind.COURSE
        assert graph.nodes[0].label == "操作系统"

        document_nodes = [
            node for node in graph.nodes if node.kind is KnowledgeGraphNodeKind.DOCUMENT
        ]
        assert [node.label for node in document_nodes] == [
            "01-process.pdf",
            "02-synchronization.pdf",
        ]
        assert [node.document_id for node in document_nodes] == list(document_ids)

        concept_nodes = [
            node for node in graph.nodes if node.kind is KnowledgeGraphNodeKind.CONCEPT
        ]
        assert [(node.label, node.frequency) for node in concept_nodes] == [
            ("进程", 4),
            ("调度", 3),
        ]
        process = concept_nodes[0]
        assert process.document_count == 2
        assert process.occurrence_count == 3
        assert [occurrence.count for occurrence in process.occurrences] == [2, 1, 1]
        assert [occurrence.page_ordinal for occurrence in process.occurrences] == [1, 1, 1]
        assert [occurrence.locator_kind for occurrence in process.occurrences] == [
            "page",
            "page",
            "page",
        ]
        assert process.occurrences[0].section_path == ("测试",)
        assert process.occurrences[0].document_name == "01-process.pdf"
        assert process.occurrences[0].revision_id
        assert process.occurrences[0].chunk_id
        assert "进程" in process.occurrences[0].excerpt

        co_occurrence_edges = [
            edge for edge in graph.edges if edge.kind is KnowledgeGraphEdgeKind.CO_OCCURS
        ]
        assert len(co_occurrence_edges) == 1
        assert co_occurrence_edges[0].weight == 3
        assert {co_occurrence_edges[0].source, co_occurrence_edges[0].target} == {
            concept_nodes[0].id,
            concept_nodes[1].id,
        }

        bounded = await service.get_course_graph(
            principal,
            course_id,
            node_limit=4,
            edge_limit=4,
        )
        assert len(bounded.nodes) == 4
        assert len(bounded.edges) <= 4
        assert bounded.truncated is True

        async with database.session(principal) as session:
            document = await session.get(DocumentModel, document_ids[1])
            assert document is not None
            document.review_status = "pending"
        review_filtered = await service.get_course_graph(
            principal,
            course_id,
            node_limit=10,
            edge_limit=20,
        )
        assert review_filtered.active_document_count == 1
        assert [
            node.document_id
            for node in review_filtered.nodes
            if node.kind is KnowledgeGraphNodeKind.DOCUMENT
        ] == [document_ids[0]]
    finally:
        await database.dispose()


@pytest.mark.integration
async def test_knowledge_graph_reserves_edge_budget_for_co_occurrences(
    test_database_url: str,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="knowledge-graph-budget-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course_id, _ = await _seed_graph_sources(database, principal)
    service = KnowledgeGraphService(
        database,
        ChineseTokenizer(course_terms=("进程", "调度")),
    )
    try:
        # Six structured edges (2 contains + 2 primary + 2 secondary) fill this budget,
        # which used to leave the co-occurrence layer empty.
        tight = await service.get_course_graph(
            principal,
            course_id,
            node_limit=10,
            edge_limit=6,
        )
        tight_concepts = [
            node for node in tight.nodes if node.kind is KnowledgeGraphNodeKind.CONCEPT
        ]
        tight_mentions = [
            edge for edge in tight.edges if edge.kind is KnowledgeGraphEdgeKind.MENTIONS
        ]
        tight_contains = [
            edge for edge in tight.edges if edge.kind is KnowledgeGraphEdgeKind.CONTAINS
        ]
        tight_co_occurrences = [
            edge for edge in tight.edges if edge.kind is KnowledgeGraphEdgeKind.CO_OCCURS
        ]
        assert len(tight_concepts) == 2
        assert len(tight_contains) == 2
        assert {edge.target for edge in tight_mentions} == {node.id for node in tight_concepts}
        assert [edge.weight for edge in tight_co_occurrences] == [3]
        assert len(tight.edges) <= 6
        assert tight.truncated is True

        # The graph page reads a concept's primary document from its first mention edge.
        full = await service.get_course_graph(
            principal,
            course_id,
            node_limit=10,
            edge_limit=20,
        )
        first_mention_weight: dict[str, int] = {}
        mention_weights: dict[str, list[int]] = {}
        for edge in full.edges:
            if edge.kind is not KnowledgeGraphEdgeKind.MENTIONS:
                continue
            first_mention_weight.setdefault(edge.target, edge.weight)
            mention_weights.setdefault(edge.target, []).append(edge.weight)
        assert mention_weights
        for target, weights in mention_weights.items():
            assert first_mention_weight[target] == max(weights)
    finally:
        await database.dispose()


@pytest.mark.integration
async def test_knowledge_graph_keeps_co_occurrences_on_a_multi_document_corpus(
    test_database_url: str,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="knowledge-graph-corpus-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course = await CourseRepository(database).create(principal, "操作系统")
    # Mirrors a real course corpus: many documents sharing a small vocabulary, so the
    # mention layer alone would consume the whole edge budget.
    vocabulary = ("缓存", "中断", "文件", "设备", "死锁", "信号", "管道", "页表", "屏障", "镜像")
    async with database.session(principal) as session:
        for index in range(17):
            await seed_document_revision(
                session,
                user_id=course.user_id,
                course_id=course.id,
                text_chunks=(
                    f"进程 调度 内存 {vocabulary[index % len(vocabulary)]}",
                    f"进程 线程 {vocabulary[(index + 5) % len(vocabulary)]}",
                ),
                active=True,
                preview=False,
            )

    service = KnowledgeGraphService(database, ChineseTokenizer(course_terms=("进程", "调度")))
    try:
        graph = await service.get_course_graph(
            principal,
            course.id,
            node_limit=48,
            edge_limit=120,
        )
        concept_nodes = [
            node for node in graph.nodes if node.kind is KnowledgeGraphNodeKind.CONCEPT
        ]
        co_occurrence_edges = [
            edge for edge in graph.edges if edge.kind is KnowledgeGraphEdgeKind.CO_OCCURS
        ]
        mention_edges = [
            edge for edge in graph.edges if edge.kind is KnowledgeGraphEdgeKind.MENTIONS
        ]
        contains_edges = [
            edge for edge in graph.edges if edge.kind is KnowledgeGraphEdgeKind.CONTAINS
        ]

        assert len(graph.edges) <= 120
        assert len(contains_edges) == 17
        assert co_occurrence_edges, "the co-occurrence layer must survive a 17-document corpus"
        assert len(co_occurrence_edges) >= 20
        assert len(concept_nodes) >= 8
        # Every selected concept keeps a mention edge, which the graph page needs for grouping.
        assert {edge.target for edge in mention_edges} >= {node.id for node in concept_nodes}
    finally:
        await database.dispose()


@pytest.mark.integration
async def test_knowledge_graph_ignores_html_structure_noise_in_source_chunks(
    test_database_url: str,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="knowledge-graph-markup-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course = await CourseRepository(database).create(principal, "网页基础")
    markup_chunk = (
        '<table><thead><tr><th colspan="2">CPU fork XML</th></tr></thead>'
        "<tbody><tr><td>CPU fork XML</td></tr></tbody></table>"
    )
    async with database.session(principal) as session:
        await seed_document_revision(
            session,
            user_id=course.user_id,
            course_id=course.id,
            text_chunks=(markup_chunk,),
            active=True,
            preview=False,
        )

    service = KnowledgeGraphService(database, ChineseTokenizer(course_terms=()))
    try:
        graph = await service.get_course_graph(
            principal,
            course.id,
            node_limit=10,
            edge_limit=20,
        )
        labels = {node.label for node in graph.nodes if node.kind is KnowledgeGraphNodeKind.CONCEPT}
        assert {"cpu", "fork", "xml"}.issubset(labels)
        assert not labels.intersection({"colspan", "tbody", "thead", "tr", "td", "table"})
        assert all(
            "colspan" not in occurrence.excerpt
            for node in graph.nodes
            if node.kind is KnowledgeGraphNodeKind.CONCEPT
            for occurrence in node.occurrences
        )
    finally:
        await database.dispose()


@pytest.mark.integration
async def test_knowledge_graph_keeps_text_after_unclosed_ignored_tag(
    test_database_url: str,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="knowledge-graph-unclosed-tag-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course = await CourseRepository(database).create(principal, "机器学习")
    async with database.session(principal) as session:
        await seed_document_revision(
            session,
            user_id=course.user_id,
            course_id=course.id,
            text_chunks=("<script>var noise = 1;<p>neural cache neural cache overview",),
            active=True,
            preview=False,
        )

    service = KnowledgeGraphService(database, ChineseTokenizer(course_terms=()))
    try:
        graph = await service.get_course_graph(
            principal,
            course.id,
            node_limit=10,
            edge_limit=20,
        )
        labels = {node.label for node in graph.nodes if node.kind is KnowledgeGraphNodeKind.CONCEPT}
        assert {"neural", "cache"}.issubset(labels)
    finally:
        await database.dispose()


@pytest.mark.integration
async def test_knowledge_graph_strips_inline_markup_and_keeps_words_apart(
    test_database_url: str,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="knowledge-graph-inline-markup-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course = await CourseRepository(database).create(principal, "认知科学")
    async with database.session(principal) as session:
        await seed_document_revision(
            session,
            user_id=course.user_id,
            course_id=course.id,
            text_chunks=(
                "<b>motion</b><em>sickness</em> <i>and</i> <sup>acute</sup>"
                " <font color=red>relief</font> "
                "<b>motion</b><em>sickness</em> <i>and</i> <sup>acute</sup>"
                " <font color=red>relief</font>",
            ),
            active=True,
            preview=False,
        )

    service = KnowledgeGraphService(database, ChineseTokenizer(course_terms=()))
    try:
        graph = await service.get_course_graph(
            principal,
            course.id,
            node_limit=10,
            edge_limit=20,
        )
        labels = {node.label for node in graph.nodes if node.kind is KnowledgeGraphNodeKind.CONCEPT}
        assert {"motion", "sickness", "acute", "relief"}.issubset(labels)
        assert "motionsickness" not in labels
        assert not labels.intersection({"b", "em", "i", "sup", "font", "color", "red"})
    finally:
        await database.dispose()


@pytest.mark.integration
async def test_knowledge_graph_route_hides_another_principals_course(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = Principal(
        subject="knowledge-graph-route-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    outsider = Principal(
        subject="knowledge-graph-route-outsider",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course_id, _ = await _seed_graph_sources(database, owner)
    settings = _settings(test_database_url, tmp_path)
    owner_app = create_app(
        settings=settings,
        database=database,
        storage=LocalStorage(tmp_path),
        principal_provider=StaticPrincipalProvider(owner),
        provider_registry=_provider_registry_without_upstream(),
    )
    outsider_app = create_app(
        settings=settings,
        database=database,
        storage=LocalStorage(tmp_path),
        principal_provider=StaticPrincipalProvider(outsider),
        provider_registry=_provider_registry_without_upstream(),
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=owner_app),
            base_url="http://testserver",
        ) as client:
            response = await client.get(
                f"/api/v1/courses/{course_id}/knowledge-graph",
                params={"node_limit": 10, "edge_limit": 20},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["course_id"] == course_id
        assert body["nodes"][0]["kind"] == "course"
        assert {node["label"] for node in body["nodes"] if node["kind"] == "concept"} == {
            "进程",
            "调度",
        }

        async with AsyncClient(
            transport=ASGITransport(app=outsider_app),
            base_url="http://testserver",
        ) as client:
            hidden = await client.get(f"/api/v1/courses/{course_id}/knowledge-graph")
        assert hidden.status_code == 404
        assert hidden.json()["code"] == "RESOURCE_NOT_FOUND"
    finally:
        await database.dispose()


@pytest.mark.integration
async def test_graph_splits_only_evidenced_senses_and_keeps_search_aliases(
    test_database_url: str,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(subject="sense-owner", authentication_method=AuthenticationMethod.LOCAL)
    course = await CourseRepository(database).create(principal, "课程")
    try:
        async with database.session(principal) as session:
            await seed_document_revision(
                session,
                user_id=course.user_id,
                course_id=course.id,
                text_chunks=(
                    "多流水线调度比较发射次序与完成次序。",
                    "非线性流水线的调度需要确定禁止启动距离。",
                    "本章介绍互连网络。互联网络连接各结点。",
                    "调度 调度 网络 网络 本章 本章 相关概念",
                    *(f"练习 {i}: 计算流水线的运行时间。" for i in range(14)),
                    "流水线的设计原则是划分功能段并重叠处理连续任务。",
                ),
                active=True,
                preview=False,
            )
        service = KnowledgeGraphService(database, ChineseTokenizer(("互联网络", "多流水线调度")))
        graph = await service.get_course_graph(principal, course.id, node_limit=100, edge_limit=300)
        by_name = {node.label: node for node in graph.nodes}
        issue = by_name["指令发射与完成调度"]
        launch = by_name["非线性流水线任务启动调度"]
        assert issue.id != launch.id
        assert "调度" in issue.search_aliases and "调度" in launch.search_aliases
        assert {o.chunk_id for o in issue.occurrences}.isdisjoint(
            o.chunk_id for o in launch.occurrences
        )
        assert issue.occurrence_count == launch.occurrence_count == 1
        pipeline = by_name["流水线"]
        assert pipeline.occurrences_truncated
        assert "设计原则" in pipeline.occurrences[0].excerpt
        assert by_name["互连网络"].frequency == 2
        assert "互联网络" in by_name["互连网络"].search_aliases
        assert {"本章", "网络", "调度", "指令数据相关"}.isdisjoint(by_name)
    finally:
        await database.dispose()
