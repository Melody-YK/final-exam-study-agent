from math import isfinite

import pytest

from study_agent.modules.semantic_map.projection import NORMALIZED_SPAN, project_embeddings


def test_projection_handles_empty_and_small_sources_deterministically() -> None:
    empty = project_embeddings([])
    one = project_embeddings([[1.0, 0.0]])
    two = project_embeddings([[1.0, 0.0], [0.0, 1.0]])

    assert empty.algorithm == "deterministic"
    assert empty.coordinates == ()
    assert one.coordinates == ((0.0, 0.0),)
    assert two.coordinates == ((-500.0, 0.0), (500.0, 0.0))


def test_projection_is_reproducible_and_finite() -> None:
    vectors = [
        [1.0, 0.0, 0.0],
        [0.9, 0.1, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.9, 0.1],
        [0.0, 0.0, 1.0],
    ]

    first = project_embeddings(vectors)
    second = project_embeddings(vectors)

    assert first.algorithm == "umap"
    assert first.coordinates == second.coordinates
    assert all(isfinite(value) for point in first.coordinates for value in point)
    assert first.bounds["min_x"] <= first.bounds["max_x"]
    assert first.bounds["min_y"] <= first.bounds["max_y"]
    assert max(
        first.bounds["max_x"] - first.bounds["min_x"], first.bounds["max_y"] - first.bounds["min_y"]
    ) == pytest.approx(NORMALIZED_SPAN)


def test_projection_rejects_mixed_dimensions_and_non_finite_values() -> None:
    with pytest.raises(ValueError, match="same non-zero dimension"):
        project_embeddings([[1.0, 0.0], [1.0]])
    with pytest.raises(ValueError, match="finite"):
        project_embeddings([[1.0, 0.0], [float("nan"), 1.0]])
