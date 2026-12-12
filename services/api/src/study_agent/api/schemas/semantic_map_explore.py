"""HTTP contracts for Atlas-lite semantic map exploration."""

from math import isfinite
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SemanticMapSearchRequest(BaseModel):
    """Body-based search keeps private query text out of URLs and access logs."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=120)
    document_id: str | None = Field(default=None, min_length=1, max_length=64)
    section: str | None = Field(default=None, min_length=1, max_length=120)
    limit: int = Field(default=200, ge=1, le=200)

    @field_validator("query", "section")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("text must not be blank")
        return normalized


class SemanticMapSearchMatchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_id: str = Field(min_length=1)
    revision_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    document_name: str = Field(min_length=1, max_length=1024)
    page_ordinal: int = Field(ge=1)
    chunk_ordinal: int = Field(ge=1)
    section_path: list[str] = Field(default_factory=list)
    x: float
    y: float

    @field_validator("x", "y")
    @classmethod
    def finite(cls, value: float) -> float:
        if not isfinite(value):
            raise ValueError("coordinates must be finite")
        return value


class SemanticMapSearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    map_version_id: str
    matches: list[SemanticMapSearchMatchResponse] = Field(default_factory=list)
    total: int = Field(ge=0)
    truncated: bool


class SemanticMapPointDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_id: str = Field(min_length=1)
    revision_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    document_name: str = Field(min_length=1, max_length=1024)
    x: float
    y: float
    locator_kind: Literal["page", "slide", "section"]
    page_ordinal: int = Field(ge=1)
    chunk_ordinal: int = Field(ge=1)
    section_path: list[str] = Field(default_factory=list)
    excerpt: str = Field(min_length=1, max_length=240)

    @field_validator("x", "y")
    @classmethod
    def finite(cls, value: float) -> float:
        if not isfinite(value):
            raise ValueError("coordinates must be finite")
        return value


class QueryOverlayRoundResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0)
    candidate_count: int = Field(ge=0)
    eligible_count: int = Field(ge=0)
    active_index: bool
    retrieval_trace_id: str | None = Field(default=None, min_length=1, max_length=255)


class QueryOverlayCandidateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_id: str = Field(min_length=1)
    revision_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    document_name: str = Field(max_length=1024)
    x: float | None = None
    y: float | None = None
    fusion_rank: int = Field(ge=0)
    round_indexes: list[int] = Field(default_factory=list)
    anchor_source: bool | None = None
    retrieval_source: bool | None = None
    cited: bool


class QueryOverlayResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_id: str = Field(min_length=1)
    query_status: str = Field(min_length=1, max_length=32)
    map_version_id: str | None = None
    rounds: list[QueryOverlayRoundResponse] = Field(default_factory=list)
    candidates: list[QueryOverlayCandidateResponse] = Field(default_factory=list)
    missing_candidate_count: int = Field(ge=0)
    provenance_available: bool


__all__ = [
    "QueryOverlayCandidateResponse",
    "QueryOverlayResponse",
    "QueryOverlayRoundResponse",
    "SemanticMapPointDetailResponse",
    "SemanticMapSearchMatchResponse",
    "SemanticMapSearchRequest",
    "SemanticMapSearchResponse",
]
