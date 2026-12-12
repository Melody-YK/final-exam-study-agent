"""HTTP response models for versioned semantic maps."""

from datetime import datetime
from math import isfinite
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class SemanticMapBuildResponse(BaseModel):
    """Safe, user-facing rebuild status; never carries paths, SQL, or text."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    status: Literal["pending", "running", "retry_wait", "succeeded", "stale", "failed", "cancelled"]
    action: Literal["rebuild", "invalidate_only"]
    requested_source_generation: int = Field(ge=1)
    attempt_count: int = Field(ge=0)
    failure_code: str | None = Field(default=None, min_length=1, max_length=128)
    updated_at: datetime


class SemanticMapBoundsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    min_x: float
    max_x: float
    min_y: float
    max_y: float

    @field_validator("min_x", "max_x", "min_y", "max_y")
    @classmethod
    def bounds_must_be_finite(cls, value: float) -> float:
        if not isfinite(value):
            raise ValueError("semantic map bounds must be finite")
        return value

    @model_validator(mode="after")
    def bounds_must_be_ordered(self) -> "SemanticMapBoundsResponse":
        if self.min_x > self.max_x or self.min_y > self.max_y:
            raise ValueError("semantic map bounds must be ordered")
        return self


class SemanticMapPointResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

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
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("x", "y")
    @classmethod
    def coordinates_must_be_finite(cls, value: float) -> float:
        if not isfinite(value):
            raise ValueError("semantic map coordinates must be finite")
        return value


class SemanticMapResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    course_id: str = Field(min_length=1)
    status: Literal["not_ready", "building", "ready", "stale"]
    version_id: str | None = None
    source_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    point_count: int = Field(ge=0)
    bounds: SemanticMapBoundsResponse | None = None
    algorithm: Literal["umap", "pca", "deterministic"] | None = None
    algorithm_version: str | None = Field(default=None, min_length=1, max_length=32)
    parameters: dict[str, object] = Field(default_factory=dict)
    random_seed: int | None = None
    embedding_model_id: str | None = None
    embedding_provider: str | None = None
    embedding_model: str | None = None
    dimensions: int | None = Field(default=None, gt=0)
    reason_code: str | None = Field(default=None, min_length=1, max_length=64)
    build: SemanticMapBuildResponse | None = None
    points: list[SemanticMapPointResponse] = Field(default_factory=list)

    @model_validator(mode="after")
    def state_matches_payload(self) -> "SemanticMapResponse":
        if self.status == "ready":
            if (
                self.version_id is None
                or self.source_fingerprint is None
                or self.bounds is None
                or self.algorithm is None
                or self.algorithm_version is None
                or self.embedding_model_id is None
                or self.dimensions is None
                or self.point_count != len(self.points)
            ):
                raise ValueError("ready semantic maps require complete projection metadata")
            if self.reason_code is not None:
                raise ValueError("ready semantic maps must not carry a reason code")
        else:
            if self.points or self.point_count != 0:
                raise ValueError("unready semantic maps must not expose points")
            if self.status == "not_ready" and self.reason_code is None:
                raise ValueError("not_ready semantic maps require a reason code")
        return self


__all__ = [
    "SemanticMapBoundsResponse",
    "SemanticMapBuildResponse",
    "SemanticMapPointResponse",
    "SemanticMapResponse",
]
