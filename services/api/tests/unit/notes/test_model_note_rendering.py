from __future__ import annotations

import pytest

from study_agent.config import AppMode, Settings
from study_agent.infrastructure.db.models import NoteCoverageUnitModel
from study_agent.modules.jobs.clock import SystemClock
from study_agent.modules.notes.demo_runner import (
    DemoNoteRunner,
    _FrozenInput,
    _Material,
    _note_prompt,
    _render_demo_note,
    _render_model_note,
    _SourceChunk,
)
from study_agent.modules.notes.service import NoteSourceSnapshot, _knowledge_points
from study_agent.providers.protocols import StructuredJsonDraft
from study_contracts import NoteBatchStyle, SourceLocator


def _material() -> _Material:
    unit = NoteCoverageUnitModel(
        id="unit-1",
        input_id="input-1",
        batch_id="batch-1",
        user_id="user-1",
        course_id="course-1",
        ordinal=1,
        unit_type="pdf_page_window",
        locator="page:1",
        content_sha256="a" * 64,
        is_substantive=True,
    )
    chunk = _SourceChunk(
        input_id="input-1",
        document_id="document-1",
        revision_id="revision-1",
        deletion_epoch=0,
        document_name="操作系统.pdf",
        media_type="application/pdf",
        chunk_id="chunk-1",
        ordinal=1,
        text="进程是操作系统进行资源分配的基本单位。",
        page_ordinal=1,
        content_sha256="b" * 64,
    )
    return _Material(
        title="操作系统复习",
        style=NoteBatchStyle.EXAM_FOCUS,
        section_path=["期末复习"],
        inputs=(
            _FrozenInput(
                input_id="input-1",
                document_id="document-1",
                revision_id="revision-1",
                deletion_epoch=0,
                content_sha256="c" * 64,
            ),
        ),
        chunks=(chunk,),
        units=(unit,),
    )


def _response(*, evidence_id: str = "chunk-1") -> StructuredJsonDraft:
    return StructuredJsonDraft(
        payload={
            "schema_version": "1.0",
            "title": "进程基础",
            "body_markdown": "进程是资源分配的基本单位。",
            "claims": [
                {
                    "id": "claim-1",
                    "text": "进程承担资源分配职责。",
                    "citation_ids": ["cite-1"],
                }
            ],
            "citations": [
                {
                    "id": "cite-1",
                    "evidence_id": evidence_id,
                    "coverage_unit_ids": ["unit-1"],
                }
            ],
            "coverage_unit_refs": ["unit-1"],
            "content_ast": {
                "schema_version": "1.0",
                "nodes": [
                    {
                        "id": "body-1",
                        "type": "paragraph",
                        "text": "进程是资源分配的基本单位。",
                        "provenance": "source_backed",
                    }
                ],
            },
        },
        model="deepseek-v4-flash",
        usage={"input_tokens": 30, "output_tokens": 20, "total_tokens": 50},
    )


def test_model_note_keeps_ai_body_separate_from_source_mapping() -> None:
    rendered = _render_model_note(_material(), _response())

    assert rendered.generated_by_model is True
    assert rendered.title == "进程基础"
    assert rendered.provider_alias == "deepseek-chat"
    assert rendered.body_markdown == "进程是资源分配的基本单位。"
    assert "来源对应" not in rendered.body_markdown
    assert "操作系统.pdf" not in rendered.body_markdown
    assert rendered.entries[0].chunk.chunk_id == "chunk-1"
    assert rendered.content_ast["nodes"][-1]["type"] == "paragraph"
    assert rendered.content_ast["nodes"][-1]["text"] == "进程承担资源分配职责。"
    assert rendered.content_ast["nodes"][-1]["children"][0]["citation_id"] == "chunk-1"


def test_model_note_rejects_unknown_evidence_reference() -> None:
    with pytest.raises(ValueError, match="no source-backed claims"):
        _render_model_note(_material(), _response(evidence_id="missing"))


def test_model_note_rebuilds_nonportable_ast_from_valid_claims() -> None:
    response = _response()
    response.payload.pop("content_ast")

    rendered = _render_model_note(_material(), response)

    assert rendered.generated_by_model is True
    assert rendered.content_ast["nodes"][0]["id"] == "model-title"


def test_exam_focus_prompt_uses_the_same_bounded_source_selection_as_rendering() -> None:
    base = _material()
    chunks = tuple(
        _SourceChunk(
            input_id="input-1",
            document_id="document-1",
            revision_id="revision-1",
            deletion_epoch=0,
            document_name="操作系统.pdf",
            media_type="application/pdf",
            chunk_id=f"chunk-{ordinal}",
            ordinal=ordinal,
            text=f"第 {ordinal} 页关键定义必须说明调度条件和易错点。",
            page_ordinal=ordinal,
            content_sha256=f"{ordinal:064x}",
        )
        for ordinal in range(1, 21)
    )
    units = tuple(
        NoteCoverageUnitModel(
            id=f"unit-{ordinal}",
            input_id="input-1",
            batch_id="batch-1",
            user_id="user-1",
            course_id="course-1",
            ordinal=ordinal,
            unit_type="pdf_page_window",
            locator=f"page:{ordinal}",
            content_sha256=f"{ordinal:064x}",
            is_substantive=True,
        )
        for ordinal in range(1, 21)
    )
    prompt = _note_prompt(
        _Material(
            title=base.title,
            style=base.style,
            section_path=base.section_path,
            inputs=base.inputs,
            chunks=chunks,
            units=units,
        )
    )

    sources = prompt.payload["sources"]
    assert isinstance(sources, list)
    assert len(sources) == 12
    assert [source["source_id"] for source in sources] == [
        f"S{ordinal}" for ordinal in range(1, 13)
    ]
    assert all("evidence_id" not in source for source in sources)
    assert "不要在响应中重复输出" in prompt.system_prompt
    assert "body_markdown 最多 6000 个中文字符" in prompt.system_prompt


def test_model_note_accepts_common_assertion_and_citations_claim_aliases() -> None:
    response = _response()
    response.payload["claims"] = [
        {"id": "claim-1", "assertion": "进程承担资源分配职责。", "citations": ["cite-1"]}
    ]

    rendered = _render_model_note(_material(), response)

    assert rendered.body_markdown == "进程是资源分配的基本单位。"
    assert rendered.content_ast["nodes"][-1]["text"] == "进程承担资源分配职责。"


def test_model_note_normalizes_answer_style_citations() -> None:
    response = _response()
    response.payload["claims"] = [
        {
            "id": "claim-1",
            "assertion": "进程承担资源分配职责。",
            "citations": [{"id": "passage-1", "chunk_id": "chunk-1"}],
        }
    ]
    response.payload["citations"] = [{"id": "passage-1", "chunk_id": "chunk-1"}]

    rendered = _render_model_note(_material(), response)

    assert rendered.entries[0].chunk.chunk_id == "chunk-1"


def test_legacy_claims_project_back_to_visible_body_blocks() -> None:
    source = NoteSourceSnapshot(
        id="source-1",
        evidence_id="chunk-1",
        document_id="document-1",
        revision_id="revision-1",
        chunk_id="chunk-1",
        document_name="操作系统.pdf",
        locator=SourceLocator(kind="page", ordinal=3),
        quote="高级调度、低级调度和中级调度",
        bounding_boxes=(),
        provenance=("native",),
        available=True,
        stale=False,
        unavailable_reason=None,
    )
    ast = {
        "nodes": [
            {
                "id": "legacy-claim",
                "type": "paragraph",
                "text": "处理机调度分为高级调度、低级调度和中级调度。",
                "children": [{"type": "citation", "citation_id": "chunk-1"}],
            }
        ]
    }
    body = """## 处理机调度

### 调度层次
- **高级调度**、**低级调度**和**中级调度**负责不同层次的资源管理。

### 来源对应
- 处理机调度分为高级调度、低级调度和中级调度。 (来源: 操作系统.pdf · 第 3 页)
"""

    points = _knowledge_points(ast, (source,), body)

    assert len(points) == 1
    assert points[0].text == "高级调度、低级调度和中级调度负责不同层次的资源管理。"
    assert points[0].source_ids == ("source-1",)


def _short_handle_response(
    payload: dict[str, object] | None = None,
) -> StructuredJsonDraft:
    return StructuredJsonDraft(
        payload=payload
        or {
            "schema_version": "1.0",
            "title": "进程基础",
            "body_markdown": "进程是资源分配的基本单位。",
            "claims": [
                {"text": "进程是资源分配的基本单位。", "sources": ["S1"]},
            ],
        },
        model="deepseek-chat",
        usage={"input_tokens": 10, "output_tokens": 10, "total_tokens": 20},
    )


def test_model_note_maps_short_source_handles_to_evidence() -> None:
    rendered = _render_model_note(_material(), _short_handle_response())

    assert rendered.generated_by_model is True
    assert rendered.entries[0].chunk.chunk_id == "chunk-1"
    claim_node = rendered.content_ast["nodes"][-1]
    assert claim_node["text"] == "进程是资源分配的基本单位。"
    assert claim_node["children"][0]["citation_id"] == "chunk-1"


def test_model_note_drops_unbacked_claims_and_keeps_partial_note() -> None:
    payload = _short_handle_response().payload
    payload["body_markdown"] = "进程是资源分配的基本单位。\n\n线程共享地址空间。"
    payload["claims"] = [
        {"text": "进程是资源分配的基本单位。", "sources": ["S1"]},
        {"text": "线程共享地址空间。", "sources": ["S9"]},
    ]

    rendered = _render_model_note(_material(), _short_handle_response(payload))

    assert len(rendered.entries) == 1
    assert "1 条结论" in rendered.body_markdown
    assert any(
        str(node.get("id", "")).startswith("model-partial-notice")
        for node in rendered.content_ast["nodes"]
    )


class _InvalidPayloadProvider:
    async def complete_json(self, request: object) -> StructuredJsonDraft:
        return StructuredJsonDraft(
            payload={"title": "无效", "body_markdown": "无效", "claims": []},
            model="fake",
            usage={},
        )


class _FakeProviderRegistry:
    def __init__(self, provider: _InvalidPayloadProvider) -> None:
        self._provider = provider

    def chat(self) -> _InvalidPayloadProvider:
        return self._provider


@pytest.mark.asyncio
async def test_model_note_falls_back_to_source_derived_on_invalid_payload() -> None:
    runner = DemoNoteRunner(
        None,  # type: ignore[arg-type]
        Settings(_env_file=None, app_mode=AppMode.LOCAL),
        SystemClock(),
        provider_registry=_FakeProviderRegistry(_InvalidPayloadProvider()),  # type: ignore[arg-type]
        phase_delay_seconds=0,
    )

    rendered = await runner._generate_note("batch-1", _material())

    assert rendered.generated_by_model is False
    assert rendered.provider_model == "source-derived-v1"
    assert "进程是操作系统进行资源分配的基本单位" in rendered.body_markdown


def test_concept_primer_style_carries_its_own_writing_contract() -> None:
    base = _material()
    prompt = _note_prompt(
        _Material(
            title=base.title,
            style=NoteBatchStyle.CONCEPT_PRIMER,
            section_path=base.section_path,
            inputs=base.inputs,
            chunks=base.chunks,
            units=base.units,
        )
    )

    instruction = prompt.payload["style_instruction"]
    assert isinstance(instruction, str)
    assert "生活类比" in instruction
    assert "常见误解" in instruction
    assert "术语对照表" in instruction
    assert "不要假设读者知道任何缩写" in instruction


def test_exam_practice_style_requires_source_labelled_questions() -> None:
    base = _material()
    prompt = _note_prompt(
        _Material(
            title=base.title,
            style=NoteBatchStyle.EXAM_PRACTICE,
            section_path=base.section_path,
            inputs=base.inputs,
            chunks=base.chunks,
            units=base.units,
        )
    )

    instruction = prompt.payload["style_instruction"]
    assert isinstance(instruction, str)
    assert "分类卡片" in instruction
    assert "详细思路" in instruction
    assert "易错" in instruction
    assert "资料习题" in instruction
    assert "整理补充" in instruction
    assert "不要编造" in instruction


@pytest.mark.parametrize(
    "style",
    [
        NoteBatchStyle.CONCEPT_PRIMER,
        NoteBatchStyle.EXAM_PRACTICE,
    ],
)
def test_new_styles_keep_every_claim_source_backed(style: NoteBatchStyle) -> None:
    base = _material()
    material = _Material(
        title=base.title,
        style=style,
        section_path=base.section_path,
        inputs=base.inputs,
        chunks=base.chunks,
        units=base.units,
    )

    rendered = _render_model_note(material, _short_handle_response())

    assert rendered.generated_by_model is True
    assert rendered.entries[0].chunk.chunk_id == "chunk-1"
    claim_node = rendered.content_ast["nodes"][-1]
    assert claim_node["children"][0]["citation_id"] == "chunk-1"


@pytest.mark.parametrize(
    "style, marker",
    [
        (NoteBatchStyle.CONCEPT_PRIMER, "概念线索"),
        (NoteBatchStyle.EXAM_PRACTICE, "可出题点"),
    ],
)
def test_new_styles_have_distinct_local_fallback(style: NoteBatchStyle, marker: str) -> None:
    base = _material()
    rendered = _render_demo_note(
        _Material(
            title=base.title,
            style=style,
            section_path=base.section_path,
            inputs=base.inputs,
            chunks=base.chunks,
            units=base.units,
        )
    )

    assert rendered.generated_by_model is False
    assert "本地摘录模式" in rendered.body_markdown
    assert marker in rendered.body_markdown
