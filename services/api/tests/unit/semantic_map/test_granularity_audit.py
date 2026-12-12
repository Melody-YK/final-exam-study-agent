import json

import pytest

from study_agent.modules.semantic_map.granularity_audit import (
    EmbeddingEstimateInputs,
    GranularityAuditSnapshot,
    GranularityBlockSnapshot,
    GranularityChunkSnapshot,
    GranularityDocumentSnapshot,
    GranularityPageSnapshot,
    audit_granularity,
    serialize_granularity_audit,
    serialize_granularity_audit_json,
)

_HASH_A = "a" * 64
_HASH_B = "b" * 64
_SENSITIVE_TEXT = "PRIVATE COURSE TEXT user@example.test"
_SENSITIVE_OBJECT = "s3://private-bucket/user-123/object-secret"
_SENSITIVE_USER = "user-identifier-456"


def _block(block_id: str, block_type: str, text: str) -> GranularityBlockSnapshot:
    return GranularityBlockSnapshot(block_id=block_id, block_type=block_type, text=text)


def _chunk(
    chunk_id: str,
    source_block_ids: object,
    content_sha256: str,
) -> GranularityChunkSnapshot:
    return GranularityChunkSnapshot(
        chunk_id=chunk_id,
        source_block_ids=source_block_ids,
        content_sha256=content_sha256,
    )


def _snapshot(*pages: GranularityPageSnapshot) -> GranularityAuditSnapshot:
    return GranularityAuditSnapshot(
        documents=(GranularityDocumentSnapshot(pages=pages),),
    )


def test_many_to_many_mapping_counts_each_valid_edge_and_cardinality() -> None:
    report = audit_granularity(
        _snapshot(
            GranularityPageSnapshot(
                page_ordinal=1,
                blocks=(
                    _block("block-a", "paragraph", "alpha"),
                    _block("block-b", "paragraph", "beta"),
                    _block("block-c", "paragraph", "gamma"),
                ),
                chunks=(
                    _chunk("chunk-a", ["block-a", "block-b"], _HASH_A),
                    _chunk("chunk-b", ["block-b", "block-c"], _HASH_B),
                ),
            )
        )
    )

    assert report.block_count == 3
    assert report.chunk_count == 2
    assert report.valid_block_chunk_link_count == 4
    assert report.dangling_reference_count == 0
    assert report.cross_page_reference_count == 0
    assert report.block_to_chunk_cardinality.zero == 0
    assert report.block_to_chunk_cardinality.one == 2
    assert report.block_to_chunk_cardinality.two == 1
    assert report.block_to_chunk_cardinality.maximum == 2


def test_dangling_and_cross_page_references_fail_closed() -> None:
    report = audit_granularity(
        _snapshot(
            GranularityPageSnapshot(
                page_ordinal=1,
                blocks=(_block("block-page-one", "paragraph", "one"),),
                chunks=(
                    _chunk("chunk-dangling", ["missing-block"], _HASH_A),
                    _chunk("chunk-cross-page", ["block-page-two"], _HASH_B),
                ),
            ),
            GranularityPageSnapshot(
                page_ordinal=2,
                blocks=(_block("block-page-two", "paragraph", "two"),),
            ),
        )
    )

    assert report.dangling_reference_count == 1
    assert report.cross_page_reference_count == 1
    assert report.valid_block_chunk_link_count == 0
    assert report.block_to_chunk_cardinality.zero == 2


def test_duplicate_hashes_and_image_blocks_are_aggregated_without_text_leakage() -> None:
    report = audit_granularity(
        _snapshot(
            GranularityPageSnapshot(
                page_ordinal=1,
                blocks=(
                    _block("text-a", "paragraph", "same text"),
                    _block("text-b", "paragraph", "same text"),
                    _block("image-a", "image", "caption must not become text"),
                    _block("other-a", "unknown", ""),
                ),
                chunks=(
                    _chunk("chunk-a", ["text-a"], _HASH_A),
                    _chunk("chunk-b", ["text-b"], _HASH_A),
                ),
            )
        )
    )

    assert report.text_block_count == 2
    assert report.image_block_count == 1
    assert report.other_block_count == 1
    assert report.unique_text_block_content_hash_count == 1
    assert report.duplicate_text_block_content_hash_count == 1
    assert report.unique_chunk_content_hash_count == 1
    assert report.duplicate_chunk_content_hash_count == 1


def test_malformed_references_are_not_mapped() -> None:
    report = audit_granularity(
        _snapshot(
            GranularityPageSnapshot(
                page_ordinal=1,
                blocks=(_block("block-a", "paragraph", "alpha"),),
                chunks=(
                    _chunk("chunk-empty", [], _HASH_A),
                    _chunk("chunk-duplicate", ["block-a", "block-a"], _HASH_B),
                    _chunk("chunk-wrong-type", "block-a", _HASH_A),
                    _chunk("chunk-non-string", ["block-a", 7], _HASH_B),
                ),
            )
        )
    )

    assert report.valid_block_chunk_link_count == 0
    assert report.malformed_reference_count == 4
    assert report.block_to_chunk_cardinality.zero == 1


def test_empty_input_is_stable_and_has_no_resource_estimate_without_inputs() -> None:
    report = audit_granularity(GranularityAuditSnapshot())

    assert report.document_count == 0
    assert report.page_count == 0
    assert report.block_count == 0
    assert report.chunk_count == 0
    assert report.block_to_chunk_cardinality.maximum == 0
    assert report.embedding_estimate.count == 0
    assert report.embedding_estimate.storage_bytes is None
    assert report.embedding_estimate.rss_bytes is None
    assert report.embedding_estimate.runtime_seconds is None


def test_embedding_estimate_uses_unique_text_hash_count_and_is_bounded() -> None:
    report = audit_granularity(
        _snapshot(
            GranularityPageSnapshot(
                page_ordinal=1,
                blocks=(
                    _block("text-a", "paragraph", "same"),
                    _block("text-b", "paragraph", "same"),
                    _block("text-c", "paragraph", "different"),
                ),
                chunks=(),
            )
        ),
        embedding_inputs=EmbeddingEstimateInputs(
            dimensions=10,
            bytes_per_dimension=4,
            storage_overhead_bytes_per_embedding=8,
            rss_bytes_per_embedding=100,
            runtime_seconds_per_embedding=0.25,
        ),
    )

    assert report.embedding_estimate.count == 2
    assert report.embedding_estimate.storage_bytes == 96
    assert report.embedding_estimate.rss_bytes == 200
    assert report.embedding_estimate.runtime_seconds == pytest.approx(0.5)


def test_sensitive_values_never_occur_in_serialized_output() -> None:
    report = audit_granularity(
        GranularityAuditSnapshot(
            documents=(
                GranularityDocumentSnapshot(
                    pages=(
                        GranularityPageSnapshot(
                            page_ordinal=1,
                            blocks=(
                                _block("block-private", "paragraph", _SENSITIVE_TEXT),
                                _block("object-private", "image", _SENSITIVE_OBJECT),
                                _block("user-private", "paragraph", _SENSITIVE_USER),
                            ),
                            chunks=(_chunk("chunk-private", ["block-private"], _HASH_A),),
                        ),
                    ),
                ),
            ),
        )
    )

    serialized = serialize_granularity_audit(report)
    encoded = serialize_granularity_audit_json(report)
    assert json.loads(encoded) == serialized
    for sensitive in (_SENSITIVE_TEXT, _SENSITIVE_OBJECT, _SENSITIVE_USER, "block-private"):
        assert sensitive not in encoded
    assert "chunk-private" not in encoded
    assert _HASH_A not in encoded
    assert "vector" not in encoded
    assert all(isinstance(value, int | float | type(None) | dict) for value in serialized.values())


def test_duplicate_block_ids_are_ambiguous_and_never_invent_a_mapping() -> None:
    report = audit_granularity(
        _snapshot(
            GranularityPageSnapshot(
                page_ordinal=1,
                blocks=(_block("same-id", "paragraph", "one"),),
                chunks=(_chunk("chunk-one", ["same-id"], _HASH_A),),
            ),
            GranularityPageSnapshot(
                page_ordinal=2,
                blocks=(_block("same-id", "paragraph", "two"),),
            ),
        )
    )

    assert report.ambiguous_block_id_count == 1
    assert report.valid_block_chunk_link_count == 0
    assert report.malformed_reference_count == 1
