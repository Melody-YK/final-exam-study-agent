import pytest
from pydantic import ValidationError

from study_agent.api.schemas.semantic_map import SemanticMapResponse


def test_not_ready_response_cannot_expose_points() -> None:
    with pytest.raises(ValidationError, match="must not expose points"):
        SemanticMapResponse.model_validate(
            {
                "course_id": "course-a",
                "status": "not_ready",
                "point_count": 1,
                "points": [
                    {
                        "chunk_id": "chunk-a",
                        "revision_id": "revision-a",
                        "document_id": "document-a",
                        "document_name": "lecture.pdf",
                        "x": 0.0,
                        "y": 0.0,
                        "locator_kind": "page",
                        "page_ordinal": 1,
                        "chunk_ordinal": 1,
                        "section_path": [],
                        "excerpt": "text",
                        "content_sha256": "a" * 64,
                    }
                ],
            }
        )


def test_ready_response_requires_finite_complete_metadata() -> None:
    with pytest.raises(ValidationError, match="bounds must be finite"):
        SemanticMapResponse.model_validate(
            {
                "course_id": "course-a",
                "status": "ready",
                "version_id": "version-a",
                "source_fingerprint": "a" * 64,
                "point_count": 0,
                "bounds": {
                    "min_x": float("nan"),
                    "max_x": 0.0,
                    "min_y": 0.0,
                    "max_y": 0.0,
                },
                "algorithm": "deterministic",
                "algorithm_version": "v1",
                "embedding_model_id": "model-a",
                "dimensions": 3,
                "points": [],
            }
        )
