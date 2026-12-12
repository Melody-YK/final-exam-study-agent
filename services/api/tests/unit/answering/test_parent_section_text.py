"""Unit tests for the zero-migration parent section aggregation."""

from study_agent.infrastructure.db.models import RevisionBlockModel
from study_agent.modules.answering.retrieval import (
    MAX_PARENT_TEXT_CHARS,
    _parent_section_text,
)

_SEQ = iter(range(1, 10_000))


def _block(
    block_id: str,
    text: str,
    reading_order: int,
    *,
    parent_block_id: str | None = None,
) -> RevisionBlockModel:
    return RevisionBlockModel(
        id=f"row-{next(_SEQ)}",
        revision_id="revision-1",
        page_ordinal=3,
        block_id=block_id,
        block_type="title" if parent_block_id is None else "paragraph",
        text=text,
        bbox_norm={"x": 0, "y": 0, "width": 1, "height": 1},
        reading_order=reading_order,
        confidence=1.0,
        source_backend="pdf-native",
        source_version="1.0",
        raw_result_ref=f"ref-{block_id}",
        parent_block_id=parent_block_id,
        section_path=["section"],
    )


def test_aggregates_siblings_under_the_same_root_ancestor() -> None:
    title = _block("title-1", "死锁", 0)
    paragraph = _block("p-1", "死锁的四个必要条件。", 1, parent_block_id="title-1")
    other_section_title = _block("title-2", "内存管理", 2)
    other_paragraph = _block("p-2", "分页与分段。", 3, parent_block_id="title-2")

    text = _parent_section_text(
        [paragraph],
        [title, paragraph, other_section_title, other_paragraph],
    )

    assert "死锁的四个必要条件" in text
    assert "死锁" in text
    assert "分页与分段" not in text


def test_returns_empty_without_page_blocks_or_sources() -> None:
    assert _parent_section_text([], []) == ""
    assert _parent_section_text([_block("p-1", "文本", 1)], []) == ""


def test_caps_parent_text_length() -> None:
    blocks = [_block("title-1", "章节标题", 0)]
    for index in range(20):
        blocks.append(_block(f"p-{index}", "长" * 500, index + 1, parent_block_id="title-1"))

    text = _parent_section_text([blocks[1]], blocks)

    assert len(text) <= MAX_PARENT_TEXT_CHARS + 1
    assert text.endswith("…")
