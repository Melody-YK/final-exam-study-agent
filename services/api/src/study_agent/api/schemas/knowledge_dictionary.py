"""HTTP contracts for the versioned course knowledge dictionary."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

DictionaryClaimKind = Literal[
    "alias",
    "definition",
    "scope",
    "prerequisite",
    "common_question",
    "constraint",
    "relation",
]
DictionaryConstraintKind = Literal["applicability", "calculation", "misconception", "boundary"]
DictionaryRelationType = Literal[
    "broader",
    "narrower",
    "prerequisite",
    "measure",
    "mechanism",
    "contrast",
    "related",
]


class DictionaryEvidenceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: str
    document_id: str
    document_name: str
    revision_id: str
    chunk_id: str
    locator_kind: Literal["page", "slide", "section"]
    page_ordinal: int = Field(ge=1)
    section_path: list[str]
    chunk_ordinal: int = Field(ge=1)
    quote: str


class DictionaryClaimResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: str
    kind: DictionaryClaimKind
    text: str
    constraint_kind: DictionaryConstraintKind | None = None
    relation_type: DictionaryRelationType | None = None
    target_concept_key: str | None = None
    ordinal: int = Field(ge=0)
    evidence: list[DictionaryEvidenceResponse]


class DictionaryEntryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: str
    course_id: str
    concept_key: str
    version: int = Field(ge=1)
    status: Literal["building", "active", "superseded", "stale", "failed"]
    stale: bool
    source_fingerprint: str
    prompt_version: str
    provider_alias: str
    provider_model: str
    usage: dict[str, int]
    failure_code: str | None = None
    failure_summary: str | None = None
    created_at: datetime
    updated_at: datetime
    activated_at: datetime | None = None
    claims: list[DictionaryClaimResponse]


class DictionaryVersionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: str
    version: int = Field(ge=1)
    status: str
    stale: bool
    provider_model: str
    created_at: datetime
    activated_at: datetime | None = None


class DictionaryVersionListResponse(BaseModel):
    concept_key: str
    versions: list[DictionaryVersionResponse]


class DictionaryJobCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    concept_keys: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("concept_keys")
    @classmethod
    def normalize_concept_keys(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values if value.strip()]
        if len(cleaned) != len(values):
            raise ValueError("concept keys must not be blank")
        return list(dict.fromkeys(cleaned))


class DictionaryJobResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: str
    status: Literal[
        "pending",
        "running",
        "retry_wait",
        "partial_success",
        "succeeded",
        "stale",
        "failed",
        "cancelled",
    ]
    source_fingerprint: str
    requested_count: int = Field(ge=0)
    completed_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    attempt_count: int = Field(ge=0)
    failure_code: str | None = None
    runner_enabled: bool
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None


__all__ = [
    "DictionaryClaimResponse",
    "DictionaryEntryResponse",
    "DictionaryEvidenceResponse",
    "DictionaryJobCreateRequest",
    "DictionaryJobResponse",
    "DictionaryVersionListResponse",
    "DictionaryVersionResponse",
]
