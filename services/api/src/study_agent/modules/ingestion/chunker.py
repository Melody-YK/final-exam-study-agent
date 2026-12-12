"""Deterministic page-, section-, and parent-aware chunk derivation."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

from study_contracts import Block, BlockType, Chunk, Page, SourceLocator, canonical_sha256

DEFAULT_MAX_CHARS = 1_200
DEFAULT_OVERLAP_CHARS = 100
# Table/formula/code blocks carry self-contained structure; mixing them with
# surrounding prose hurts both retrieval precision and quote fidelity.
_ATOMIC_BLOCK_TYPES = frozenset({BlockType.TABLE, BlockType.FORMULA, BlockType.CODE})


def chunk_pages(
    pages: Sequence[Page],
    *,
    revision_id: str,
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap_chars: int = DEFAULT_OVERLAP_CHARS,
) -> list[Chunk]:
    """Derive stable chunks without crossing a source page or section boundary."""

    if not revision_id.strip():
        raise ValueError("revision_id must not be blank")
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    if overlap_chars < 0:
        raise ValueError("overlap_chars must not be negative")
    page_ordinals = [page.ordinal for page in pages]
    if page_ordinals != sorted(set(page_ordinals)):
        raise ValueError("pages must be ordered by unique ordinal")

    drafts: list[_ChunkDraft] = []
    for page in pages:
        drafts.extend(_chunk_page(page, max_chars=max_chars, overlap_chars=overlap_chars))

    chunks: list[Chunk] = []
    for ordinal, draft in enumerate(drafts, start=1):
        content_sha256 = hashlib.sha256(draft.text.encode("utf-8")).hexdigest()
        identity = canonical_sha256(
            {
                "revision_id": revision_id,
                "locator": draft.locator.model_dump(mode="json"),
                "section_path": list(draft.section_path),
                "source_block_ids": list(draft.source_block_ids),
                "content_sha256": content_sha256,
            }
        )
        chunks.append(
            Chunk(
                id=f"chunk-{identity[:32]}",
                revision_id=revision_id,
                text=draft.text,
                locator=draft.locator,
                section_path=list(draft.section_path),
                source_block_ids=list(draft.source_block_ids),
                token_count_estimate=max(1, (len(draft.text) + 3) // 4),
                content_sha256=content_sha256,
                ordinal=ordinal,
            )
        )
    return chunks


class _ChunkDraft:
    __slots__ = ("locator", "section_path", "source_block_ids", "text")

    def __init__(
        self,
        *,
        text: str,
        locator: SourceLocator,
        section_path: tuple[str, ...],
        source_block_ids: tuple[str, ...],
    ) -> None:
        self.text = text
        self.locator = locator
        self.section_path = section_path
        self.source_block_ids = source_block_ids


def _chunk_page(page: Page, *, max_chars: int, overlap_chars: int) -> list[_ChunkDraft]:
    blocks = sorted(page.blocks, key=lambda block: block.reading_order)
    by_id = {block.id: block for block in blocks}
    drafts: list[_ChunkDraft] = []
    current_texts: list[str] = []
    current_ids: list[str] = []
    current_section: tuple[str, ...] | None = None
    locator = SourceLocator(kind=page.source_kind, ordinal=page.ordinal)

    def flush() -> None:
        nonlocal current_texts, current_ids
        if not current_texts:
            return
        assert current_section is not None
        drafts.append(
            _ChunkDraft(
                text="\n\n".join(current_texts),
                locator=locator,
                section_path=current_section,
                source_block_ids=tuple(current_ids),
            )
        )
        current_texts = []
        current_ids = []

    for block in blocks:
        if not block.text:
            continue
        section = tuple(block.section_path)
        if current_section is not None and section != current_section:
            flush()
        current_section = section

        # Atomic blocks (table/formula/code) never share a chunk with prose:
        # flush the running buffer, emit the block on its own, then flush again
        # so the following prose starts a fresh chunk.
        atomic = block.type in _ATOMIC_BLOCK_TYPES
        candidate = _joined_length(current_texts, block.text)
        if not atomic and current_texts and candidate <= max_chars:
            current_texts.append(block.text)
            _append_unique(current_ids, block.id)
            continue
        if current_texts:
            flush()

        context_blocks = _parent_chain(block, by_id)
        context_texts = [parent.text for parent in context_blocks if parent.text]
        context_ids = [parent.id for parent in context_blocks if parent.text]
        context_texts = _fit_context(context_texts, max_chars=max_chars)
        context_length = len("\n\n".join(context_texts))
        separator_length = 2 if context_texts else 0
        fragment_limit = max(1, max_chars - context_length - separator_length)
        overlap = max(0, min(overlap_chars, fragment_limit // 4))
        fragments = _split_text(block.text, fragment_limit, overlap)

        for index, fragment in enumerate(fragments):
            current_texts = [*context_texts, fragment]
            current_ids = []
            for source_id in (*context_ids, block.id):
                _append_unique(current_ids, source_id)
            if index < len(fragments) - 1:
                flush()
        if atomic:
            flush()

    flush()
    return drafts


def _parent_chain(block: Block, by_id: dict[str, Block]) -> list[Block]:
    chain: list[Block] = []
    seen = {block.id}
    parent_id = block.parent_id
    while parent_id is not None:
        if parent_id in seen:
            raise ValueError("block parent relationship contains a cycle")
        seen.add(parent_id)
        parent = by_id.get(parent_id)
        if parent is None:
            raise ValueError("block parent is missing from its page")
        chain.append(parent)
        parent_id = parent.parent_id
    chain.reverse()
    return chain


def _fit_context(texts: list[str], *, max_chars: int) -> list[str]:
    if not texts or max_chars <= 3:
        return []
    budget = max(1, min(max_chars // 3, max_chars - 1))
    joined = " > ".join(texts)
    if len(joined) > budget:
        joined = joined[:budget] if budget <= 3 else joined[: budget - 3].rstrip() + "..."
    return [joined]


def _split_text(text: str, limit: int, overlap: int = 0) -> list[str]:
    """Split on sentence/newline boundaries; consecutive fragments overlap.

    The overlap is carved out of the fragment budget (``step = limit - overlap``)
    so every fragment stays within ``limit`` while still repeating roughly
    ``overlap`` trailing characters from its predecessor.
    """
    if len(text) <= limit:
        return [text]
    fragments: list[str] = []
    start = 0
    while start < len(text):
        window_end = min(start + limit, len(text))
        if window_end >= len(text):
            fragment = text[start:].strip()
            if fragment:
                fragments.append(fragment)
            break
        boundary = max(
            text.rfind("\n", start, window_end + 1),
            text.rfind("。", start, window_end + 1),
            text.rfind(" ", start, window_end + 1),
        )
        if boundary <= start:
            boundary = window_end
        elif text[boundary] == "。":
            boundary += 1
        fragment = text[start:boundary].strip()
        if fragment:
            fragments.append(fragment)
        start = max(boundary - overlap, start + 1) if overlap else boundary
        start = min(start, len(text))
    return fragments


def _joined_length(parts: list[str], value: str) -> int:
    if not parts:
        return len(value)
    return sum(len(part) for part in parts) + len(value) + 2 * len(parts)


def _append_unique(values: list[str], value: str) -> None:
    if value not in values:
        values.append(value)
