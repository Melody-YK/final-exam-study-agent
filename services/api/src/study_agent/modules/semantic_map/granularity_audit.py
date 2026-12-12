"""Privacy-safe aggregate auditing of ingestion granularity.

The input snapshots mirror the normalized document/page/block/chunk hierarchy,
but the public report contains only aggregate counts and bounded numeric
estimates. Source text, identifiers, content hashes, object references, user
identifiers, and vectors are never returned or logged by this module.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from math import isfinite

MAX_EMBEDDING_DIMENSIONS = 1_000_000
MAX_BYTES_PER_DIMENSION = 64
MAX_BYTES_PER_EMBEDDING = 1 << 40
MAX_ESTIMATED_BYTES = (1 << 63) - 1
MAX_SECONDS_PER_EMBEDDING = 86_400.0
MAX_ESTIMATED_RUNTIME_SECONDS = 1_000_000_000_000.0
_TEXT_BLOCK_TYPES = frozenset({"text", "title", "paragraph", "table", "formula", "code"})


@dataclass(frozen=True, slots=True)
class GranularityBlockSnapshot:
    """Private block input projected from one ``RevisionBlockModel`` row."""

    block_id: str = field(repr=False)
    block_type: str
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class GranularityChunkSnapshot:
    """Private chunk input projected from one ``RevisionChunkModel`` row."""

    chunk_id: str = field(repr=False)
    source_block_ids: object = field(repr=False)
    content_sha256: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class GranularityPageSnapshot:
    """Private page input for one normalized revision page."""

    page_ordinal: int
    blocks: Sequence[GranularityBlockSnapshot] = field(default=(), repr=False)
    chunks: Sequence[GranularityChunkSnapshot] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class GranularityDocumentSnapshot:
    """Private input for one document's selected revision.

    The document and revision identifiers are intentionally unnecessary. The
    containing snapshot establishes the reference scope without retaining a
    user- or source-identifying value.
    """

    pages: Sequence[GranularityPageSnapshot] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class GranularityAuditSnapshot:
    """Complete in-memory source for a pure granularity audit."""

    documents: Sequence[GranularityDocumentSnapshot] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class EmbeddingEstimateInputs:
    """Bounded assumptions for estimating unique text-block embedding costs."""

    dimensions: int | None = None
    bytes_per_dimension: int = 4
    storage_overhead_bytes_per_embedding: int = 0
    rss_bytes_per_embedding: int | None = None
    runtime_seconds_per_embedding: float | None = None

    def __post_init__(self) -> None:
        if self.dimensions is not None and not 1 <= self.dimensions <= MAX_EMBEDDING_DIMENSIONS:
            raise ValueError("dimensions are outside the supported audit range")
        if not 1 <= self.bytes_per_dimension <= MAX_BYTES_PER_DIMENSION:
            raise ValueError("bytes_per_dimension is outside the supported audit range")
        if not 0 <= self.storage_overhead_bytes_per_embedding <= MAX_BYTES_PER_EMBEDDING:
            raise ValueError("storage overhead is outside the supported audit range")
        if self.rss_bytes_per_embedding is not None and not (
            0 <= self.rss_bytes_per_embedding <= MAX_BYTES_PER_EMBEDDING
        ):
            raise ValueError("RSS input is outside the supported audit range")
        if self.runtime_seconds_per_embedding is not None and (
            not isfinite(self.runtime_seconds_per_embedding)
            or not 0.0 <= self.runtime_seconds_per_embedding <= MAX_SECONDS_PER_EMBEDDING
        ):
            raise ValueError("runtime input is outside the supported audit range")


@dataclass(frozen=True, slots=True)
class BlockToChunkCardinalityDistribution:
    """Fixed-size histogram of valid chunk links per block."""

    zero: int
    one: int
    two: int
    three_to_five: int
    six_to_ten: int
    eleven_or_more: int
    maximum: int


@dataclass(frozen=True, slots=True)
class EmbeddingEstimate:
    """Aggregate block-embedding count, assumptions, and derived costs."""

    count: int
    dimensions: int | None
    bytes_per_dimension: int | None
    storage_overhead_bytes_per_embedding: int | None
    storage_bytes: int | None
    rss_bytes_per_embedding: int | None
    rss_bytes: int | None
    runtime_seconds_per_embedding: float | None
    runtime_seconds: float | None


@dataclass(frozen=True, slots=True)
class GranularityAuditReport:
    """Privacy-safe aggregate result with no source-bearing fields."""

    document_count: int
    page_count: int
    block_count: int
    chunk_count: int
    text_block_count: int
    image_block_count: int
    other_block_count: int
    block_to_chunk_cardinality: BlockToChunkCardinalityDistribution
    valid_block_chunk_link_count: int
    dangling_reference_count: int
    cross_page_reference_count: int
    malformed_reference_count: int
    ambiguous_block_id_count: int
    ambiguous_chunk_id_count: int
    unique_text_block_content_hash_count: int
    duplicate_text_block_content_hash_count: int
    unique_chunk_content_hash_count: int
    duplicate_chunk_content_hash_count: int
    invalid_chunk_content_hash_count: int
    embedding_estimate: EmbeddingEstimate

    def to_dict(self) -> dict[str, object]:
        """Return the explicit aggregate-only serialization allowlist."""

        return serialize_granularity_audit(self)

    def to_json(self) -> str:
        """Return deterministic aggregate-only JSON."""

        return serialize_granularity_audit_json(self)


@dataclass(frozen=True, slots=True)
class _BlockOccurrence:
    page_index: int
    block_index: int


@dataclass(frozen=True, slots=True)
class _ChunkOccurrence:
    page_index: int
    chunk_index: int


def audit_granularity(
    snapshot: GranularityAuditSnapshot,
    *,
    embedding_inputs: EmbeddingEstimateInputs | None = None,
) -> GranularityAuditReport:
    """Compute aggregate-only granularity metrics from an ingestion snapshot.

    Block references are resolved only within their containing document. A
    malformed ``source_block_ids`` value invalidates that chunk's entire
    reference set. Missing, ambiguous, and cross-page targets are counted but
    never treated as valid links, so the audit cannot invent a mapping.
    """

    document_count = len(snapshot.documents)
    page_count = 0
    block_count = 0
    chunk_count = 0
    text_block_count = 0
    image_block_count = 0
    other_block_count = 0
    valid_link_count = 0
    dangling_reference_count = 0
    cross_page_reference_count = 0
    malformed_reference_count = 0
    ambiguous_block_id_count = 0
    ambiguous_chunk_id_count = 0
    invalid_chunk_content_hash_count = 0

    text_hashes: Counter[str] = Counter()
    chunk_hashes: Counter[str] = Counter()
    cardinalities: list[int] = []

    for document in snapshot.documents:
        pages = tuple(document.pages)
        page_count += len(pages)
        blocks_by_id: dict[str, list[_BlockOccurrence]] = defaultdict(list)
        chunks_by_id: Counter[str] = Counter()
        links_by_block: dict[_BlockOccurrence, set[_ChunkOccurrence]] = defaultdict(set)

        for page_index, page in enumerate(pages):
            blocks = tuple(page.blocks)
            chunks = tuple(page.chunks)
            block_count += len(blocks)
            chunk_count += len(chunks)

            for block_index, block in enumerate(blocks):
                occurrence = _BlockOccurrence(page_index, block_index)
                if _valid_identifier(block.block_id):
                    blocks_by_id[block.block_id].append(occurrence)
                else:
                    malformed_reference_count += 1

                block_type = _normalized_block_type(block.block_type)
                text = block.text
                if block_type == "image":
                    image_block_count += 1
                elif block_type in _TEXT_BLOCK_TYPES and isinstance(text, str) and text.strip():
                    text_block_count += 1
                    text_hashes[hashlib.sha256(text.encode("utf-8")).hexdigest()] += 1
                else:
                    other_block_count += 1

            for chunk in chunks:
                if _valid_identifier(chunk.chunk_id):
                    chunks_by_id[chunk.chunk_id] += 1
                else:
                    malformed_reference_count += 1
                if _is_sha256(chunk.content_sha256):
                    chunk_hashes[chunk.content_sha256.casefold()] += 1
                else:
                    invalid_chunk_content_hash_count += 1

        ambiguous_blocks = {
            block_id for block_id, occurrences in blocks_by_id.items() if len(occurrences) != 1
        }
        ambiguous_chunks = {
            chunk_id for chunk_id, occurrence_count in chunks_by_id.items() if occurrence_count != 1
        }
        ambiguous_block_id_count += len(ambiguous_blocks)
        ambiguous_chunk_id_count += len(ambiguous_chunks)

        for page_index, page in enumerate(pages):
            for chunk_index, chunk in enumerate(page.chunks):
                if not _valid_identifier(chunk.chunk_id):
                    continue
                if chunk.chunk_id in ambiguous_chunks:
                    malformed_reference_count += 1
                    continue

                source_block_ids = _validated_source_block_ids(chunk.source_block_ids)
                if source_block_ids is None:
                    malformed_reference_count += 1
                    continue

                chunk_occurrence = _ChunkOccurrence(page_index, chunk_index)
                for block_id in source_block_ids:
                    occurrences = blocks_by_id.get(block_id)
                    if occurrences is None:
                        dangling_reference_count += 1
                        continue
                    if block_id in ambiguous_blocks:
                        malformed_reference_count += 1
                        continue
                    block_occurrence = occurrences[0]
                    if block_occurrence.page_index != page_index:
                        cross_page_reference_count += 1
                        continue
                    links_by_block[block_occurrence].add(chunk_occurrence)
                    valid_link_count += 1

        for page_index, page in enumerate(pages):
            for block_index, _block in enumerate(page.blocks):
                cardinalities.append(
                    len(links_by_block.get(_BlockOccurrence(page_index, block_index), set()))
                )

    unique_text_hash_count = len(text_hashes)
    return GranularityAuditReport(
        document_count=document_count,
        page_count=page_count,
        block_count=block_count,
        chunk_count=chunk_count,
        text_block_count=text_block_count,
        image_block_count=image_block_count,
        other_block_count=other_block_count,
        block_to_chunk_cardinality=_cardinality_distribution(cardinalities),
        valid_block_chunk_link_count=valid_link_count,
        dangling_reference_count=dangling_reference_count,
        cross_page_reference_count=cross_page_reference_count,
        malformed_reference_count=malformed_reference_count,
        ambiguous_block_id_count=ambiguous_block_id_count,
        ambiguous_chunk_id_count=ambiguous_chunk_id_count,
        unique_text_block_content_hash_count=unique_text_hash_count,
        duplicate_text_block_content_hash_count=sum(text_hashes.values()) - unique_text_hash_count,
        unique_chunk_content_hash_count=len(chunk_hashes),
        duplicate_chunk_content_hash_count=sum(chunk_hashes.values()) - len(chunk_hashes),
        invalid_chunk_content_hash_count=invalid_chunk_content_hash_count,
        embedding_estimate=_embedding_estimate(unique_text_hash_count, embedding_inputs),
    )


def audit_ingestion_snapshot(
    snapshot: GranularityAuditSnapshot,
    *,
    embedding_inputs: EmbeddingEstimateInputs | None = None,
) -> GranularityAuditReport:
    """Alias naming the normalized-ingestion use case explicitly."""

    return audit_granularity(snapshot, embedding_inputs=embedding_inputs)


def serialize_granularity_audit(report: GranularityAuditReport) -> dict[str, object]:
    """Serialize a report through an explicit privacy-safe field allowlist."""

    cardinality = report.block_to_chunk_cardinality
    estimate = report.embedding_estimate
    return {
        "document_count": report.document_count,
        "page_count": report.page_count,
        "block_count": report.block_count,
        "chunk_count": report.chunk_count,
        "text_block_count": report.text_block_count,
        "image_block_count": report.image_block_count,
        "other_block_count": report.other_block_count,
        "block_to_chunk_cardinality": {
            "zero": cardinality.zero,
            "one": cardinality.one,
            "two": cardinality.two,
            "three_to_five": cardinality.three_to_five,
            "six_to_ten": cardinality.six_to_ten,
            "eleven_or_more": cardinality.eleven_or_more,
            "maximum": cardinality.maximum,
        },
        "valid_block_chunk_link_count": report.valid_block_chunk_link_count,
        "dangling_reference_count": report.dangling_reference_count,
        "cross_page_reference_count": report.cross_page_reference_count,
        "malformed_reference_count": report.malformed_reference_count,
        "ambiguous_block_id_count": report.ambiguous_block_id_count,
        "ambiguous_chunk_id_count": report.ambiguous_chunk_id_count,
        "unique_text_block_content_hash_count": report.unique_text_block_content_hash_count,
        "duplicate_text_block_content_hash_count": (report.duplicate_text_block_content_hash_count),
        "unique_chunk_content_hash_count": report.unique_chunk_content_hash_count,
        "duplicate_chunk_content_hash_count": report.duplicate_chunk_content_hash_count,
        "invalid_chunk_content_hash_count": report.invalid_chunk_content_hash_count,
        "embedding_estimate": {
            "count": estimate.count,
            "dimensions": estimate.dimensions,
            "bytes_per_dimension": estimate.bytes_per_dimension,
            "storage_overhead_bytes_per_embedding": (estimate.storage_overhead_bytes_per_embedding),
            "storage_bytes": estimate.storage_bytes,
            "rss_bytes_per_embedding": estimate.rss_bytes_per_embedding,
            "rss_bytes": estimate.rss_bytes,
            "runtime_seconds_per_embedding": estimate.runtime_seconds_per_embedding,
            "runtime_seconds": estimate.runtime_seconds,
        },
    }


def serialize_granularity_audit_json(report: GranularityAuditReport) -> str:
    """Return deterministic JSON containing only aggregate numeric metrics."""

    return json.dumps(
        serialize_granularity_audit(report),
        allow_nan=False,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )


def _validated_source_block_ids(value: object) -> tuple[str, ...] | None:
    if isinstance(value, str | bytes | bytearray) or not isinstance(value, Sequence):
        return None
    identifiers = tuple(value)
    if not identifiers:
        return None
    if any(not _valid_identifier(identifier) for identifier in identifiers):
        return None
    typed_identifiers = tuple(
        identifier for identifier in identifiers if isinstance(identifier, str)
    )
    if len(typed_identifiers) != len(set(typed_identifiers)):
        return None
    return typed_identifiers


def _valid_identifier(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()


def _normalized_block_type(value: object) -> str:
    raw = getattr(value, "value", value)
    return raw.casefold() if isinstance(raw, str) else ""


def _is_sha256(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    return all(character in "0123456789abcdefABCDEF" for character in value)


def _cardinality_distribution(
    cardinalities: Sequence[int],
) -> BlockToChunkCardinalityDistribution:
    return BlockToChunkCardinalityDistribution(
        zero=sum(cardinality == 0 for cardinality in cardinalities),
        one=sum(cardinality == 1 for cardinality in cardinalities),
        two=sum(cardinality == 2 for cardinality in cardinalities),
        three_to_five=sum(3 <= cardinality <= 5 for cardinality in cardinalities),
        six_to_ten=sum(6 <= cardinality <= 10 for cardinality in cardinalities),
        eleven_or_more=sum(cardinality >= 11 for cardinality in cardinalities),
        maximum=max(cardinalities, default=0),
    )


def _embedding_estimate(
    count: int,
    inputs: EmbeddingEstimateInputs | None,
) -> EmbeddingEstimate:
    if inputs is None:
        return EmbeddingEstimate(
            count=count,
            dimensions=None,
            bytes_per_dimension=None,
            storage_overhead_bytes_per_embedding=None,
            storage_bytes=None,
            rss_bytes_per_embedding=None,
            rss_bytes=None,
            runtime_seconds_per_embedding=None,
            runtime_seconds=None,
        )

    storage_bytes: int | None = None
    if inputs.dimensions is not None:
        per_embedding = (
            inputs.dimensions * inputs.bytes_per_dimension
            + inputs.storage_overhead_bytes_per_embedding
        )
        storage_bytes = _bounded_product(count, per_embedding)

    rss_bytes = (
        None
        if inputs.rss_bytes_per_embedding is None
        else _bounded_product(count, inputs.rss_bytes_per_embedding)
    )
    runtime_seconds: float | None = None
    if inputs.runtime_seconds_per_embedding is not None:
        candidate = count * inputs.runtime_seconds_per_embedding
        if isfinite(candidate) and candidate <= MAX_ESTIMATED_RUNTIME_SECONDS:
            runtime_seconds = candidate

    return EmbeddingEstimate(
        count=count,
        dimensions=inputs.dimensions,
        bytes_per_dimension=inputs.bytes_per_dimension,
        storage_overhead_bytes_per_embedding=inputs.storage_overhead_bytes_per_embedding,
        storage_bytes=storage_bytes,
        rss_bytes_per_embedding=inputs.rss_bytes_per_embedding,
        rss_bytes=rss_bytes,
        runtime_seconds_per_embedding=inputs.runtime_seconds_per_embedding,
        runtime_seconds=runtime_seconds,
    )


def _bounded_product(left: int, right: int) -> int | None:
    value = left * right
    return value if value <= MAX_ESTIMATED_BYTES else None


__all__ = [
    "MAX_BYTES_PER_DIMENSION",
    "MAX_BYTES_PER_EMBEDDING",
    "MAX_EMBEDDING_DIMENSIONS",
    "MAX_ESTIMATED_BYTES",
    "MAX_ESTIMATED_RUNTIME_SECONDS",
    "MAX_SECONDS_PER_EMBEDDING",
    "BlockToChunkCardinalityDistribution",
    "EmbeddingEstimate",
    "EmbeddingEstimateInputs",
    "GranularityAuditReport",
    "GranularityAuditSnapshot",
    "GranularityBlockSnapshot",
    "GranularityChunkSnapshot",
    "GranularityDocumentSnapshot",
    "GranularityPageSnapshot",
    "audit_granularity",
    "audit_ingestion_snapshot",
    "serialize_granularity_audit",
    "serialize_granularity_audit_json",
]
