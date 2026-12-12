from __future__ import annotations

from dataclasses import replace

import pytest

from study_agent.modules.knowledge_dictionary.evidence import (
    DictionaryEvidenceBundle,
    DictionaryEvidenceChunk,
)
from study_agent.modules.knowledge_dictionary.generation import (
    DictionaryCandidate,
    DictionaryGenerationError,
    build_dictionary_prompt,
    coerce_dictionary_draft,
)
from study_agent.modules.knowledge_dictionary.pipeline import pipeline_source_ids


def _bundle() -> DictionaryEvidenceBundle:
    chunks = (
        DictionaryEvidenceChunk(
            handle="S1",
            document_id="document-1",
            document_name="01-pipeline.pdf",
            revision_id="revision-1",
            chunk_id="chunk-1",
            locator_kind="page",
            page_ordinal=42,
            section_path=("流水线",),
            chunk_ordinal=1,
            text="流水线通过重叠执行提高吞吐率。",
            quote="流水线通过重叠执行提高吞吐率。",
            content_sha256="a" * 64,
        ),
        DictionaryEvidenceChunk(
            handle="S2",
            document_id="document-1",
            document_name="01-pipeline.pdf",
            revision_id="revision-1",
            chunk_id="chunk-2",
            locator_kind="page",
            page_ordinal=43,
            section_path=("流水线",),
            chunk_ordinal=2,
            text="加速比衡量流水线的效果, 计算时还需计入停顿。",
            quote="实际性能还需计入停顿。",
            content_sha256="b" * 64,
        ),
    )
    return DictionaryEvidenceBundle(
        concept_key="concept:pipeline",
        concept_label="流水线",
        tokenizer_version="jieba-v1",
        source_fingerprint="c" * 64,
        chunks=chunks,
    )


def _candidates() -> tuple[DictionaryCandidate, ...]:
    return (
        DictionaryCandidate("concept:pipeline", "流水线"),
        DictionaryCandidate("concept:speedup", "加速比"),
    )


def test_build_prompt_exposes_only_short_handles_and_existing_targets() -> None:
    prompt = build_dictionary_prompt(_bundle(), _candidates())

    assert prompt.response_schema_version == "1.0"
    sources = prompt.payload["sources"]
    assert isinstance(sources, list)
    assert [source["source_id"] for source in sources] == ["S1", "S2"]
    candidates = prompt.payload["candidate_concepts"]
    assert candidates == [
        {"concept_key": "concept:pipeline", "label": "流水线"},
        {"concept_key": "concept:speedup", "label": "加速比"},
    ]


def test_coercion_accepts_only_cited_claims_and_existing_relation_targets() -> None:
    draft = coerce_dictionary_draft(
        _bundle(),
        {
            "aliases": [{"text": "指令流水线", "sources": ["S1"]}],
            "definition": {"text": "让多条指令在时间上重叠执行。", "sources": ["S1"]},
            "scope": {"text": "用于分析吞吐率和停顿。", "sources": ["S2"]},
            "prerequisites": [
                {"text": "理解时钟周期。", "sources": ["missing"]},
                {"text": "理解指令执行阶段。", "sources": ["S1"]},
            ],
            "constraints": [
                {"kind": "calculation", "text": "必须计入停顿。", "sources": ["S2"]},
                {"kind": "made_up", "text": "非法约束。", "sources": ["S1"]},
            ],
            "relations": [
                {
                    "target_concept_key": "concept:speedup",
                    "relation_type": "measure",
                    "text": "流水线效果可由加速比衡量。",
                    "sources": ["S2"],
                },
                {
                    "target_concept_key": "concept:invented",
                    "relation_type": "related",
                    "text": "模型自行发明概念。",
                    "sources": ["S1"],
                },
            ],
        },
        _candidates(),
    )

    assert [(claim.kind, claim.text) for claim in draft.claims] == [
        ("alias", "指令流水线"),
        ("definition", "让多条指令在时间上重叠执行。"),
        ("scope", "用于分析吞吐率和停顿。"),
        ("prerequisite", "理解指令执行阶段。"),
        ("constraint", "必须计入停顿。"),
        ("relation", "流水线效果可由加速比衡量。"),
    ]
    relation = draft.claims[-1]
    assert relation.target_concept_key == "concept:speedup"
    assert relation.relation_type == "measure"
    assert draft.dropped_claims == 3


def test_missing_or_uncited_definition_fails_the_concept() -> None:
    with pytest.raises(DictionaryGenerationError, match="definition"):
        coerce_dictionary_draft(
            _bundle(),
            {
                "definition": {"text": "没有来源的定义。", "sources": ["S9"]},
            },
            _candidates(),
        )


def test_duplicate_claims_are_removed_after_validation() -> None:
    draft = coerce_dictionary_draft(
        _bundle(),
        {
            "definition": {"text": "定义。", "sources": ["S1"]},
            "aliases": [
                {"text": "定义。", "sources": ["S1"]},
                {"text": "定义。", "sources": ["S2"]},
            ],
        },
        _candidates(),
    )

    assert [claim.kind for claim in draft.claims] == ["alias", "definition"]
    assert draft.dropped_claims == 1


def test_discourse_target_is_rejected_in_prompt_and_response() -> None:
    candidate = DictionaryCandidate("concept:chapter", "本章")
    prompt = build_dictionary_prompt(_bundle(), (candidate,))
    assert prompt.payload["candidate_concepts"] == []
    result = coerce_dictionary_draft(
        _bundle(),
        {
            "definition": {"text": "课程定义", "sources": ["S1"]},
            "aliases": [{"text": "本节", "sources": ["S1"]}],
            "relations": [
                {
                    "text": "本章讲述此主题",
                    "sources": ["S1"],
                    "target_concept_key": candidate.key,
                    "relation_type": "related",
                }
            ],
        },
        (candidate,),
    )
    assert result.dropped_claims == 2
    assert [claim.kind for claim in result.claims] == ["definition"]


def test_dependency_definition_must_cover_the_classes_in_its_citations() -> None:
    bundle = _bundle()
    bundle = replace(
        bundle,
        concept_label="指令数据相关",
        chunks=(
            replace(bundle.chunks[0], text="RAW 是真相关。"),
            replace(bundle.chunks[1], text="WAR 和 WAW 属于名相关。"),
        ),
    )
    definition = {"text": "只有写读相关需要传值。", "sources": ["S1", "S2"]}
    with pytest.raises(DictionaryGenerationError, match="dependency classes"):
        coerce_dictionary_draft(bundle, {"definition": definition}, ())
    definition["text"] = "指令访问同名位置受序约束, RAW 传值, WAR 和 WAW 为名相关。"
    definition["sources"] = ["S1"]
    with pytest.raises(DictionaryGenerationError, match="dependency classes"):
        coerce_dictionary_draft(bundle, {"definition": definition}, ())
    definition["sources"] = ["S1", "S2"]
    draft = coerce_dictionary_draft(
        bundle, {"definition": definition, "aliases": [{"text": "RAW", "sources": ["S1"]}]}, ()
    )
    assert [claim.kind for claim in draft.claims] == ["definition"]


def test_pipeline_definition_requires_cited_stages_and_overlap_between_tasks() -> None:
    bundle = _bundle()
    design = "连续任务、专门部件、段后寄存器, 各段尽量等时。"
    split = "一个任务拆成几个子任务, 各交给独立的功能部件。"
    overlap = "一次重叠执行方式, 就是一种简单的指令流水线。"
    chunks = (
        replace(bundle.chunks[0], text=design),
        replace(bundle.chunks[1], text=split),
        replace(bundle.chunks[1], handle="S3", text=overlap),
    )
    bundle = replace(bundle, chunks=chunks)
    assert pipeline_source_ids({c.handle: c.text for c in chunks}) == {"S2", "S3"}
    for incomplete in (
        design,
        split,
        "不同任务在不同段重叠执行。",
        "任务拆成几个阶段, 多条指令在同一段内重叠执行。",
    ):
        with pytest.raises(DictionaryGenerationError, match="定义"):
            coerce_dictionary_draft(
                bundle, {"definition": {"text": incomplete, "sources": ["S2", "S3"]}}, ()
            )
    for complete in (
        "任务分成多个阶段, 各由专用部件处理。不同任务可以在不同阶段同时执行。",
        "任务拆成几个阶段。前一任务进入下一段时, 后一任务就能接手空出来的段。",
    ):
        for citation in ("S2", "S3"):
            with pytest.raises(DictionaryGenerationError, match="引用"):
                coerce_dictionary_draft(
                    bundle, {"definition": {"text": complete, "sources": [citation]}}, ()
                )
        draft = coerce_dictionary_draft(
            bundle, {"definition": {"text": complete, "sources": ["S2", "S3"]}}, ()
        )
        assert draft.claims[0].text == complete

    example = "第 k 条「执行」与第 k+1 条「取指」同时进行"
    bundle = replace(bundle, chunks=(*chunks, replace(chunks[2], handle="S4", text=example)))
    assert pipeline_source_ids({c.handle: c.text for c in bundle.chunks}) == {"S2", "S4"}
    reviewed = coerce_dictionary_draft(
        bundle, {"definition": {"text": design, "sources": ["S1"]}}, ()
    ).claims[0]
    assert reviewed.evidence_handles == ("S2", "S4")
    assert "不同任务在不同阶段重叠执行" in reviewed.text
    assert example in reviewed.text
    # Both teaching statements must support the editorial definition.
    bundle = replace(bundle, chunks=tuple(c for c in bundle.chunks if c.handle != "S2"))
    bundle = replace(bundle, chunks=(*bundle.chunks, replace(chunks[1], text="将任务分段。")))
    with pytest.raises(DictionaryGenerationError, match="定义"):
        coerce_dictionary_draft(bundle, {"definition": {"text": design, "sources": ["S1"]}}, ())


@pytest.mark.parametrize(
    ("subject", "target", "kind", "explanation", "source", "accepted"),
    [
        ("CPI", "吞吐率", "contrast", "IPC 与 CPI 互为倒数。", "IPC=1/CPI", False),
        ("CPI", "每个时钟周期完成的指令数 (IPC)", "related", "IPC=1/CPI", "IPC=1/CPI", True),
        ("CPI", "每个时钟周期完成的指令数 (IPC)", "related", "IPC=1/CPI", "IPCC", False),
        (
            "非线性流水线任务启动调度",
            "流水线",
            "broader",
            "用于流水线。",
            "流水线按间隔启动任务",
            False,
        ),
        (
            "非线性流水线任务启动调度",
            "流水线",
            "related",
            "用于流水线。",
            "流水线按间隔启动任务",
            True,
        ),
    ],
)
def test_relation_requires_correct_endpoint_and_compatible_kind(
    subject: str, target: str, kind: str, explanation: str, source: str, accepted: bool
) -> None:
    bundle = _bundle()
    bundle = replace(
        bundle, concept_label=subject, chunks=(replace(bundle.chunks[0], text=source),)
    )
    payload = {
        "definition": {"text": "示例定义。", "sources": ["S1"]},
        "relations": [
            {
                "target_concept_key": "t",
                "relation_type": kind,
                "text": explanation,
                "sources": ["S1"],
            }
        ],
    }
    result = coerce_dictionary_draft(bundle, payload, (DictionaryCandidate("t", target),))
    assert any(c.kind == "relation" for c in result.claims) == accepted


@pytest.mark.parametrize(
    ("source_label", "target_label", "source_text"),
    [
        (
            "每条指令的平均时钟周期数 (CPI)",
            "每个时钟周期完成的指令数 (IPC)",
            "计量口径相同, IPC=1/CPI。",
        ),
        (
            "非线性流水线任务启动调度",
            "流水线",
            "非线性流水线的调度是指寻找无冲突的任务输入节奏。",
        ),
    ],
)
def test_reviewed_relation_requires_explicit_current_evidence_and_a_unique_target(
    source_label: str, target_label: str, source_text: str
) -> None:
    bundle = _bundle()
    evidence = replace(bundle.chunks[1], text=source_text)
    bundle = replace(bundle, concept_label=source_label, chunks=(bundle.chunks[0], evidence))
    target = DictionaryCandidate("graph-target", target_label)
    payload = {"definition": {"text": "课程定义", "sources": ["S1"]}}
    result = coerce_dictionary_draft(bundle, payload, (target,))
    edge = result.claims[-1]
    assert (edge.kind, edge.relation_type, edge.target_concept_key) == (
        "relation",
        "related",
        target.key,
    )
    assert edge.evidence_handles == ("S2",)
    assert edge.text in source_text
    for candidates in ((), (target, DictionaryCandidate("ambiguous", target_label))):
        assert len(coerce_dictionary_draft(bundle, payload, candidates).claims) == 1
    no_statement = replace(bundle, chunks=(replace(evidence, text=target_label),))
    assert (
        len(
            coerce_dictionary_draft(
                no_statement, {"definition": {"text": "课程定义", "sources": ["S2"]}}, (target,)
            ).claims
        )
        == 1
    )
