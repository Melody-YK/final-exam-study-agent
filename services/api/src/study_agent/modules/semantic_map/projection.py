"""Deterministic two-dimensional projections for stored embeddings."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite

PROJECTION_ALGORITHM_VERSION = "semantic-map-projection-v2"
NORMALIZED_SPAN = 1_000.0
RANDOM_SEED = 42


@dataclass(frozen=True, slots=True)
class ProjectionResult:
    algorithm: str
    algorithm_version: str
    parameters: dict[str, object]
    random_seed: int | None
    coordinates: tuple[tuple[float, float], ...]
    bounds: dict[str, float]


def project_embeddings(vectors: Sequence[Sequence[float]]) -> ProjectionResult:
    """Project vectors with deterministic small-data fallbacks and finite output."""

    count = len(vectors)
    if count == 0:
        return ProjectionResult(
            algorithm="deterministic",
            algorithm_version=PROJECTION_ALGORITHM_VERSION,
            parameters={"reason": "empty"},
            random_seed=None,
            coordinates=(),
            bounds={"min_x": 0.0, "max_x": 0.0, "min_y": 0.0, "max_y": 0.0},
        )
    dimensions = len(vectors[0])
    if dimensions == 0 or any(len(vector) != dimensions for vector in vectors):
        raise ValueError("all embedding vectors must have the same non-zero dimension")
    if any(not isfinite(float(value)) for vector in vectors for value in vector):
        raise ValueError("embedding vectors must contain only finite values")
    if count == 1:
        return _result("deterministic", {"reason": "single-point"}, None, ((0.0, 0.0),))
    if count == 2:
        return _result(
            "deterministic",
            {"reason": "two-points"},
            None,
            ((-1.0, 0.0), (1.0, 0.0)),
        )
    if count < 5:
        return _result(
            "pca",
            {"reason": "small-sample"},
            RANDOM_SEED,
            _pca(vectors),
        )

    try:
        umap_coordinates = _umap(vectors)
        return _result(
            "umap",
            {
                "metric": "cosine",
                "n_neighbors": min(15, count - 1),
                "min_dist": 0.1,
                "low_memory": True,
                "n_jobs": 1,
            },
            RANDOM_SEED,
            umap_coordinates,
        )
    except ImportError:
        pca_coordinates = _pca(vectors)
        return _result("pca", {"reason": "umap-unavailable"}, RANDOM_SEED, pca_coordinates)


def _umap(vectors: Sequence[Sequence[float]]) -> tuple[tuple[float, float], ...]:
    import numpy as np
    from umap import UMAP  # type: ignore[import-untyped]

    matrix = np.asarray(vectors, dtype=np.float64)
    reducer = UMAP(
        n_components=2,
        n_neighbors=min(15, len(vectors) - 1),
        min_dist=0.1,
        metric="cosine",
        random_state=RANDOM_SEED,
        transform_seed=RANDOM_SEED,
        low_memory=True,
        n_jobs=1,
    )
    projected = reducer.fit_transform(matrix)
    return tuple((float(row[0]), float(row[1])) for row in projected)


def _pca(vectors: Sequence[Sequence[float]]) -> tuple[tuple[float, float], ...]:
    import numpy as np

    matrix = np.asarray(vectors, dtype=np.float64)
    centered = matrix - matrix.mean(axis=0, keepdims=True)
    if not np.any(centered):
        return tuple((float(index), 0.0) for index in range(len(vectors)))
    _, _, vh = np.linalg.svd(centered, full_matrices=False)
    components = vh[:2].T
    projected = centered @ components
    if projected.shape[1] == 1:
        projected = np.column_stack((projected[:, 0], np.zeros(len(vectors))))
    return tuple((float(row[0]), float(row[1])) for row in projected)


def _result(
    algorithm: str,
    parameters: dict[str, object],
    random_seed: int | None,
    coordinates: Sequence[tuple[float, float]],
) -> ProjectionResult:
    raw = tuple((float(x), float(y)) for x, y in coordinates)
    if any(not isfinite(value) for point in raw for value in point):
        raise ValueError("projection produced non-finite coordinates")
    raw_xs = [point[0] for point in raw]
    raw_ys = [point[1] for point in raw]
    center_x = (min(raw_xs) + max(raw_xs)) / 2
    center_y = (min(raw_ys) + max(raw_ys)) / 2
    span = max(max(raw_xs) - min(raw_xs), max(raw_ys) - min(raw_ys))
    scale = 1.0 if span == 0 else NORMALIZED_SPAN / span
    normalized = tuple(((x - center_x) * scale, (y - center_y) * scale) for x, y in raw)
    xs = [point[0] for point in normalized]
    ys = [point[1] for point in normalized]
    return ProjectionResult(
        algorithm=algorithm,
        algorithm_version=PROJECTION_ALGORITHM_VERSION,
        parameters=parameters,
        random_seed=random_seed,
        coordinates=normalized,
        bounds={
            "min_x": min(xs),
            "max_x": max(xs),
            "min_y": min(ys),
            "max_y": max(ys),
        },
    )


__all__ = [
    "NORMALIZED_SPAN",
    "PROJECTION_ALGORITHM_VERSION",
    "RANDOM_SEED",
    "ProjectionResult",
    "project_embeddings",
]
