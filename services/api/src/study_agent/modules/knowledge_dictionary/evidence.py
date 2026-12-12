"""Bounded, deterministic source bundles for course dictionary generation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from sqlalchemy import select

from study_agent.identity.principal import Principal
from study_agent.infrastructure.db.models import (
    CourseModel,
    DocumentModel,
    DocumentRevisionModel,
    RevisionChunkModel,
    UserModel,
)
from study_agent.infrastructure.db.session import Database
from study_agent.modules.knowledge_dictionary.pipeline import overlap_example, pipeline_source_ids
from study_agent.modules.knowledge_graph.service import KnowledgeGraphNode

PROMPT_VERSION = "knowledge-dictionary-v6"


@dataclass(frozen=True, slots=True)
class DictionaryEvidenceChunk:
    handle: str
    document_id: str
    document_name: str
    revision_id: str
    chunk_id: str
    locator_kind: str
    page_ordinal: int
    section_path: tuple[str, ...]
    chunk_ordinal: int
    text: str
    quote: str
    content_sha256: str


@dataclass(frozen=True, slots=True)
class DictionaryEvidenceBundle:
    concept_key: str
    concept_label: str
    tokenizer_version: str
    source_fingerprint: str
    chunks: tuple[DictionaryEvidenceChunk, ...]


def _fingerprint(
    *,
    concept_key: str,
    tokenizer_version: str,
    chunks: tuple[DictionaryEvidenceChunk, ...],
) -> str:
    payload = {
        "concept_key": concept_key,
        "prompt_version": PROMPT_VERSION,
        "tokenizer_version": tokenizer_version,
        "sources": [[chunk.revision_id, chunk.chunk_id, chunk.content_sha256] for chunk in chunks],
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


async def build_evidence_bundle(
    database: Database,
    principal: Principal,
    *,
    concept: KnowledgeGraphNode,
    tokenizer_version: str,
    max_chunks: int,
    max_chars: int,
) -> DictionaryEvidenceBundle | None:
    if concept.kind.value != "concept":
        return None
    occurrences = list(concept.occurrences)
    if not occurrences:
        return None
    eligible = (
        select(RevisionChunkModel, DocumentModel.id, DocumentModel.filename)
        .join(DocumentRevisionModel, DocumentRevisionModel.id == RevisionChunkModel.revision_id)
        .join(DocumentModel, DocumentModel.id == DocumentRevisionModel.document_id)
        .join(CourseModel, CourseModel.id == DocumentModel.course_id)
        .join(UserModel, UserModel.id == CourseModel.user_id)
        .where(
            DocumentModel.active_revision_id == RevisionChunkModel.revision_id,
            DocumentModel.deleted_at.is_(None),
            DocumentModel.review_status == "approved",
            DocumentModel.corpus_role == "corpus",
            CourseModel.deleted_at.is_(None),
            CourseModel.lifecycle == "active",
            UserModel.subject == principal.subject,
            UserModel.authentication_method == principal.authentication_method.value,
        )
    )
    quotes = {occ.chunk_id: occ.excerpt for occ in occurrences}
    async with database.session(principal) as session:
        rows = (
            await session.execute(eligible.where(RevisionChunkModel.id.in_(quotes.keys())))
        ).all()
        by_id = {chunk.id: (chunk, doc_id, name) for chunk, doc_id, name in rows}
        selected = [
            by_id[occ.chunk_id]
            for occ in occurrences
            if occ.chunk_id in by_id and by_id[occ.chunk_id][0].revision_id == occ.revision_id
        ]
        if concept.label == "流水线":
            # An example may name the two instructions and stages without repeating the headword.
            revisions = {chunk.revision_id for chunk, _, _ in selected if "重叠" in chunk.text}
            if revisions:
                examples = (
                    eligible.where(
                        RevisionChunkModel.revision_id.in_(revisions),
                        RevisionChunkModel.text.contains("取指"),
                        RevisionChunkModel.text.contains("执行"),
                        RevisionChunkModel.text.contains("同时"),
                    )
                    .order_by(RevisionChunkModel.revision_id, RevisionChunkModel.ordinal)
                    .limit(24)
                )
                for chunk, doc_id, name in await session.execute(examples):
                    example = overlap_example(chunk.text)
                    if example:
                        if chunk.id not in quotes:
                            selected.append((chunk, doc_id, name))
                            quotes[chunk.id] = example
                        break
            prioritized = pipeline_source_ids({chunk.id: chunk.text for chunk, _, _ in selected})
            selected.sort(key=lambda item: item[0].id not in prioritized)
    evidence: list[DictionaryEvidenceChunk] = []
    seen: set[str] = set()
    selected_chars = 0
    for chunk, doc_id, name in selected:
        if chunk.id in seen or not chunk.text.strip():
            continue
        remaining = max_chars - selected_chars
        if remaining <= 0:
            break
        text = chunk.text.strip()[:remaining]
        if not text:
            continue
        seen.add(chunk.id)
        selected_chars += len(text)
        evidence.append(
            DictionaryEvidenceChunk(
                handle=f"S{len(evidence) + 1}",
                document_id=doc_id,
                document_name=name,
                revision_id=chunk.revision_id,
                chunk_id=chunk.id,
                locator_kind=chunk.locator_kind,
                page_ordinal=chunk.page_ordinal,
                section_path=tuple(chunk.section_path),
                chunk_ordinal=chunk.ordinal,
                text=text,
                quote=quotes[chunk.id],
                content_sha256=chunk.content_sha256,
            )
        )
        if len(evidence) >= max_chunks:
            break
    if not evidence:
        return None
    frozen = tuple(evidence)
    return DictionaryEvidenceBundle(
        concept_key=concept.id,
        concept_label=concept.label,
        tokenizer_version=tokenizer_version,
        source_fingerprint=_fingerprint(
            concept_key=concept.id,
            tokenizer_version=tokenizer_version,
            chunks=frozen,
        ),
        chunks=frozen,
    )


__all__ = [
    "PROMPT_VERSION",
    "DictionaryEvidenceBundle",
    "DictionaryEvidenceChunk",
    "build_evidence_bundle",
]
