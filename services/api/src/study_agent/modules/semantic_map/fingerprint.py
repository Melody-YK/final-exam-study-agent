"""Stable source snapshots and fingerprints for semantic map projections."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

from study_agent.modules.ingestion.index_runner import EmbeddingModelIdentity
from study_contracts.canonical import canonical_json_bytes, canonical_sha256

SOURCE_FINGERPRINT_VERSION = "semantic-map-source-v2"


@dataclass(frozen=True, slots=True)
class ActiveDocumentSnapshot:
    user_id: str
    course_id: str
    document_id: str
    document_name: str
    deletion_epoch: int
    revision_id: str


@dataclass(frozen=True, slots=True)
class SourceChunkSnapshot:
    document_id: str
    revision_id: str
    chunk_id: str
    chunk_ordinal: int
    content_sha256: str


@dataclass(frozen=True, slots=True)
class ActiveEmbeddingSnapshot:
    user_id: str
    course_id: str
    model: EmbeddingModelIdentity
    documents: tuple[ActiveDocumentSnapshot, ...]
    chunks: tuple[SourceChunkSnapshot, ...]
    embeddings: tuple[EmbeddingSnapshot, ...]
    source_fingerprint: str


@dataclass(frozen=True, slots=True)
class EmbeddingSnapshot:
    embedding_row_id: str
    user_id: str
    course_id: str
    document_id: str
    document_name: str
    deletion_epoch: int
    revision_id: str
    chunk_id: str
    chunk_ordinal: int
    text: str
    locator_kind: str
    page_ordinal: int
    section_path: tuple[str, ...]
    content_sha256: str
    vector: tuple[float, ...]


def vector_digest(vector: Sequence[float]) -> str:
    """Digest the canonical vector values without exposing the vector itself."""

    return hashlib.sha256(canonical_json_bytes([float(value) for value in vector])).hexdigest()


def source_fingerprint(
    *,
    user_id: str,
    course_id: str,
    model: EmbeddingModelIdentity,
    documents: Sequence[ActiveDocumentSnapshot],
    chunks: Sequence[SourceChunkSnapshot],
    embeddings: Sequence[EmbeddingSnapshot],
) -> str:
    """Return an order-independent digest of the complete active map input set."""

    document_records = sorted(
        (
            item.user_id,
            item.course_id,
            item.document_id,
            item.document_name,
            item.deletion_epoch,
            item.revision_id,
        )
        for item in documents
    )
    chunk_records = sorted(
        (
            item.document_id,
            item.revision_id,
            item.chunk_id,
            item.chunk_ordinal,
            item.content_sha256,
        )
        for item in chunks
    )
    embedding_records = sorted(
        (
            item.user_id,
            item.course_id,
            item.document_id,
            item.document_name,
            item.deletion_epoch,
            item.revision_id,
            item.chunk_id,
            item.chunk_ordinal,
            item.page_ordinal,
            item.locator_kind,
            list(item.section_path),
            item.content_sha256,
            vector_digest(item.vector),
        )
        for item in embeddings
    )
    return canonical_sha256(
        {
            "version": SOURCE_FINGERPRINT_VERSION,
            "user_id": user_id,
            "course_id": course_id,
            "model": {
                "id": model.id,
                "provider": model.provider,
                "model": model.model,
                "dimensions": model.dimensions,
                "distance": model.distance,
                "contract_version": model.contract_version,
            },
            "documents": document_records,
            "chunks": chunk_records,
            "embeddings": embedding_records,
        }
    )


__all__ = [
    "SOURCE_FINGERPRINT_VERSION",
    "ActiveDocumentSnapshot",
    "ActiveEmbeddingSnapshot",
    "EmbeddingSnapshot",
    "SourceChunkSnapshot",
    "source_fingerprint",
    "vector_digest",
]
