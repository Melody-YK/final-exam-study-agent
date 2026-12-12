from dataclasses import replace

from study_agent.modules.ingestion.index_runner import EmbeddingModelIdentity
from study_agent.modules.semantic_map.fingerprint import (
    ActiveDocumentSnapshot,
    EmbeddingSnapshot,
    SourceChunkSnapshot,
    source_fingerprint,
)


def _fixture() -> tuple[
    EmbeddingModelIdentity,
    list[ActiveDocumentSnapshot],
    list[SourceChunkSnapshot],
    list[EmbeddingSnapshot],
]:
    model = EmbeddingModelIdentity(
        id="model-a",
        provider="provider-a",
        model="embedding-a",
        dimensions=3,
        distance="cosine",
        contract_version="1",
    )
    documents = [
        ActiveDocumentSnapshot(
            user_id="user-a",
            course_id="course-a",
            document_id="document-a",
            document_name="lecture.pdf",
            deletion_epoch=0,
            revision_id="revision-a",
        )
    ]
    chunks = [
        SourceChunkSnapshot(
            document_id="document-a",
            revision_id="revision-a",
            chunk_id="chunk-a",
            chunk_ordinal=1,
            content_sha256="a" * 64,
        )
    ]
    embeddings = [
        EmbeddingSnapshot(
            embedding_row_id="embedding-a",
            user_id="user-a",
            course_id="course-a",
            document_id="document-a",
            document_name="lecture.pdf",
            deletion_epoch=0,
            revision_id="revision-a",
            chunk_id="chunk-a",
            chunk_ordinal=1,
            text="virtual memory",
            locator_kind="page",
            page_ordinal=1,
            section_path=("memory",),
            content_sha256="a" * 64,
            vector=(1.0, 0.0, 0.0),
        )
    ]
    return model, documents, chunks, embeddings


def _digest(
    model: EmbeddingModelIdentity,
    documents: list[ActiveDocumentSnapshot],
    chunks: list[SourceChunkSnapshot],
    embeddings: list[EmbeddingSnapshot],
) -> str:
    return source_fingerprint(
        user_id="user-a",
        course_id="course-a",
        model=model,
        documents=documents,
        chunks=chunks,
        embeddings=embeddings,
    )


def test_fingerprint_is_order_independent() -> None:
    model, documents, chunks, embeddings = _fixture()
    documents.append(replace(documents[0], document_id="document-b", revision_id="revision-b"))
    chunks.append(
        replace(chunks[0], document_id="document-b", revision_id="revision-b", chunk_id="chunk-b")
    )
    embeddings.append(
        replace(
            embeddings[0],
            embedding_row_id="embedding-b",
            document_id="document-b",
            revision_id="revision-b",
            chunk_id="chunk-b",
        )
    )

    assert _digest(model, documents, chunks, embeddings) == _digest(
        model,
        list(reversed(documents)),
        list(reversed(chunks)),
        list(reversed(embeddings)),
    )


def test_fingerprint_changes_with_source_model_or_vector_identity() -> None:
    model, documents, chunks, embeddings = _fixture()
    baseline = _digest(model, documents, chunks, embeddings)

    assert baseline != _digest(model, [replace(documents[0], deletion_epoch=1)], chunks, embeddings)
    assert baseline != _digest(
        model, documents, [replace(chunks[0], revision_id="revision-b")], embeddings
    )
    assert baseline != _digest(
        model, documents, chunks, [replace(embeddings[0], vector=(0.0, 1.0, 0.0))]
    )
    assert baseline != _digest(replace(model, id="model-b"), documents, chunks, embeddings)


def test_fingerprint_ignores_embedding_row_identity() -> None:
    """Re-indexing deletes and reinserts equivalent rows; that must not read as new source."""

    model, documents, chunks, embeddings = _fixture()
    baseline = _digest(model, documents, chunks, embeddings)

    assert baseline == _digest(
        model,
        documents,
        chunks,
        [replace(embeddings[0], embedding_row_id="reindexed-embedding-row")],
    )


def test_fingerprint_changes_with_content_hash_locator_and_section() -> None:
    model, documents, chunks, embeddings = _fixture()
    baseline = _digest(model, documents, chunks, embeddings)

    assert baseline != _digest(
        model, documents, chunks, [replace(embeddings[0], content_sha256="c" * 64)]
    )
    assert baseline != _digest(model, documents, chunks, [replace(embeddings[0], page_ordinal=7)])
    assert baseline != _digest(
        model, documents, chunks, [replace(embeddings[0], section_path=("storage",))]
    )
    assert baseline != _digest(
        model,
        [replace(documents[0], document_name="renamed.pdf")],
        chunks,
        [replace(embeddings[0], document_name="renamed.pdf")],
    )
