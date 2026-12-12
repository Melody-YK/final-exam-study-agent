from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select

from services.api.tests.integration.retrieval_helpers import seed_document_revision
from study_agent.identity.principal import AuthenticationMethod, Principal
from study_agent.infrastructure.db.migrations import upgrade_database
from study_agent.infrastructure.db.models import RevisionChunkModel
from study_agent.infrastructure.db.session import Database
from study_agent.modules.courses.repository import CourseRepository
from study_agent.modules.knowledge_dictionary.evidence import PROMPT_VERSION, build_evidence_bundle
from study_agent.modules.knowledge_dictionary.generation import DictionaryClaimDraft
from study_agent.modules.knowledge_dictionary.service import (
    DictionarySourceChanged,
    KnowledgeDictionaryNotFound,
    KnowledgeDictionaryService,
)
from study_agent.modules.knowledge_graph import KnowledgeGraphService
from study_agent.modules.retrieval.tokenizer import ChineseTokenizer


@pytest.mark.integration
async def test_dictionary_entry_round_trip_versions_and_staleness(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    del tmp_path
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="dictionary-service-owner",
        authentication_method=AuthenticationMethod.LOCAL,
    )
    course = await CourseRepository(database).create(principal, "计算机系统结构")
    async with database.session(principal) as session:
        seeded = await seed_document_revision(
            session,
            user_id=course.user_id,
            course_id=course.id,
            text_chunks=("流水线 通过重叠执行提高吞吐率 流水线",),
            active=True,
            preview=False,
        )
    graph_service = KnowledgeGraphService(database, ChineseTokenizer(("流水线",)))
    dictionary_service = KnowledgeDictionaryService(database)
    try:
        graph = await graph_service.get_course_graph(
            principal, course.id, node_limit=10, edge_limit=20
        )
        concept = next(node for node in graph.nodes if node.label == "流水线")
        bundle = await build_evidence_bundle(
            database,
            principal,
            concept=concept,
            tokenizer_version=graph.tokenizer_version,
            max_chunks=6,
            max_chars=8000,
        )
        assert bundle is not None
        claims = (
            DictionaryClaimDraft(
                kind="definition",
                text="流水线让多条指令在时间上重叠执行。",
                evidence_handles=("S1",),
            ),
            DictionaryClaimDraft(
                kind="constraint",
                text="计算实际性能时必须计入停顿。",
                evidence_handles=("S1",),
                constraint_kind="calculation",
            ),
        )

        first_id = await dictionary_service.save_generated_entry(
            principal,
            course.id,
            concept_key=concept.id,
            bundle=bundle,
            claims=claims,
            prompt_version=PROMPT_VERSION,
            provider_alias="deepseek",
            provider_model="cheap-model",
            usage={"input_tokens": 10, "output_tokens": 20},
        )
        first = await dictionary_service.get_entry(principal, course.id, concept.id)
        assert first.id == first_id
        assert first.version == 1
        assert first.status == "active"
        assert first.stale is False
        assert [claim.kind for claim in first.claims] == ["definition", "constraint"]
        assert first.claims[0].evidence[0].quote

        async with database.session(principal) as session:
            chunk = await session.scalar(
                select(RevisionChunkModel).where(
                    RevisionChunkModel.revision_id == seeded.revision_id
                )
            )
            assert chunk is not None
            chunk.content_sha256 = "f" * 64

        stale = await dictionary_service.get_entry(principal, course.id, concept.id)
        assert stale.stale is True

        with pytest.raises(DictionarySourceChanged):
            await dictionary_service.save_generated_entry(
                principal,
                course.id,
                concept_key=concept.id,
                bundle=bundle,
                claims=claims,
                prompt_version=PROMPT_VERSION,
                provider_alias="deepseek",
                provider_model="cheap-model",
                usage={},
            )
        bundle = await build_evidence_bundle(
            database,
            principal,
            concept=concept,
            tokenizer_version=graph.tokenizer_version,
            max_chunks=6,
            max_chars=8000,
        )
        assert bundle is not None
        second_id = await dictionary_service.save_generated_entry(
            principal,
            course.id,
            concept_key=concept.id,
            bundle=bundle,
            claims=claims,
            prompt_version=PROMPT_VERSION,
            provider_alias="deepseek",
            provider_model="cheap-model",
            usage={"input_tokens": 11, "output_tokens": 21},
        )
        second = await dictionary_service.get_entry(principal, course.id, concept.id)
        assert second.id == second_id
        assert second.version == 2
        versions = await dictionary_service.list_versions(principal, course.id, concept.id)
        assert [(version.version, version.status) for version in versions] == [
            (2, "active"),
            (1, "superseded"),
        ]

        outsider = Principal(
            subject="dictionary-service-outsider",
            authentication_method=AuthenticationMethod.LOCAL,
        )
        with pytest.raises(KnowledgeDictionaryNotFound):
            await dictionary_service.get_entry(outsider, course.id, concept.id)
    finally:
        await database.dispose()


@pytest.mark.integration
async def test_pipeline_bundle_reserves_room_for_a_cited_cross_task_example(
    test_database_url: str,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    principal = Principal(
        subject="pipeline-evidence-owner", authentication_method=AuthenticationMethod.LOCAL
    )
    try:
        course = await CourseRepository(database).create(principal, "计算机系统结构")
        example = "第 k 条「执行」与第 k+1 条「取指」同时进行"
        async with database.session(principal) as session:
            seeded = await seed_document_revision(
                session,
                user_id=course.user_id,
                course_id=course.id,
                active=True,
                preview=False,
                text_chunks=(
                    "流水线 一个任务拆成几个子任务, 各交给独立的功能部件。",
                    "重叠执行方式是一种简单的指令流水线。",
                    example,
                ),
            )
        graph = await KnowledgeGraphService(
            database, ChineseTokenizer(("流水线",))
        ).get_course_graph(principal, course.id, node_limit=100, edge_limit=100)
        pipeline = next(n for n in graph.nodes if n.label == "流水线")
        assert seeded.chunk_ids[2] not in {o.chunk_id for o in pipeline.occurrences}
        bundle = await build_evidence_bundle(
            database,
            principal,
            concept=pipeline,
            tokenizer_version=graph.tokenizer_version,
            max_chunks=2,
            max_chars=8000,
        )
        assert bundle is not None
        assert [c.chunk_id for c in bundle.chunks] == [seeded.chunk_ids[0], seeded.chunk_ids[2]]
        assert bundle.chunks[1].quote == example
        assert bundle.chunks[1].revision_id == seeded.revision_id
    finally:
        await database.dispose()
