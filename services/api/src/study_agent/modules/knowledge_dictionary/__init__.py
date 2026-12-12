"""Versioned evidence-backed course dictionary."""

from study_agent.modules.knowledge_dictionary.evidence import (
    DictionaryEvidenceBundle,
    DictionaryEvidenceChunk,
    build_evidence_bundle,
)
from study_agent.modules.knowledge_dictionary.generation import (
    DictionaryClaimDraft,
    DictionaryGenerationError,
    build_dictionary_prompt,
    coerce_dictionary_draft,
    generate_dictionary_draft,
)
from study_agent.modules.knowledge_dictionary.service import (
    KnowledgeDictionaryNotFound,
    KnowledgeDictionaryService,
)

__all__ = [
    "DictionaryClaimDraft",
    "DictionaryEvidenceBundle",
    "DictionaryEvidenceChunk",
    "DictionaryGenerationError",
    "KnowledgeDictionaryNotFound",
    "KnowledgeDictionaryService",
    "build_dictionary_prompt",
    "build_evidence_bundle",
    "coerce_dictionary_draft",
    "generate_dictionary_draft",
]
