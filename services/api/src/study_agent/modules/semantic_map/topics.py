"""Deterministic exploratory topics derived from stored semantic-map embeddings.

The pipeline is independent from the two-dimensional map and from retrieval. It
returns only bounded identifiers, memberships, parameters, and aggregate quality
metrics; it never returns source text, vectors, or map coordinates and never
calls an embedding provider.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite, sqrt
from string import hexdigits
from typing import Literal

import numpy as np
from numpy.typing import NDArray

TOPIC_ALGORITHM_VERSION = "semantic-map-topics-v1"
TopicStatus = Literal["ready", "failed_quality", "not_applicable"]
TOPIC_STATUS_READY: TopicStatus = "ready"
TOPIC_STATUS_FAILED_QUALITY: TopicStatus = "failed_quality"
TOPIC_STATUS_NOT_APPLICABLE: TopicStatus = "not_applicable"

FloatMatrix = NDArray[np.float64]
FloatVector = NDArray[np.float64]
IntVector = NDArray[np.int64]
MetricFunction = Callable[..., float]


class TopicPipelineError(ValueError):
    """Base class for fail-closed topic input and integrity errors."""


class TopicInputError(TopicPipelineError):
    """Raised when vectors cannot form one valid model/dimension cohort."""


class TopicIntegrityError(TopicPipelineError):
    """Raised when a supposedly identical content hash has different vectors."""


@dataclass(frozen=True, slots=True)
class TopicEmbedding:
    """One stored embedding and its stable, non-sensitive identity."""

    item_id: str
    embedding_model_id: str
    content_sha256: str
    vector: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class TopicPipelineParameters:
    """Pinned algorithm parameters recorded with every derived result."""

    umap_components: int = 10
    umap_neighbors: int = 30
    umap_min_dist: float = 0.0
    random_seed: int = 42
    hdbscan_min_cluster_size: int = 10
    hdbscan_min_samples: int = 10
    metric: str = "cosine"

    def __post_init__(self) -> None:
        if self.umap_components != 10:
            raise TopicInputError("exploratory topics require UMAP10")
        if self.umap_neighbors < 2:
            raise TopicInputError("UMAP neighbors must be at least two")
        if not isfinite(self.umap_min_dist) or self.umap_min_dist < 0:
            raise TopicInputError("UMAP minimum distance must be finite and non-negative")
        if self.hdbscan_min_cluster_size < 2 or self.hdbscan_min_samples < 1:
            raise TopicInputError("HDBSCAN parameters are below their safe minimum")
        if self.metric != "cosine":
            raise TopicInputError("exploratory topics require cosine input distance")

    def as_dict(self) -> dict[str, object]:
        return {
            "umap_components": self.umap_components,
            "umap_neighbors": self.umap_neighbors,
            "umap_min_dist": self.umap_min_dist,
            "random_seed": self.random_seed,
            "hdbscan_min_cluster_size": self.hdbscan_min_cluster_size,
            "hdbscan_min_samples": self.hdbscan_min_samples,
            "metric": self.metric,
        }


@dataclass(frozen=True, slots=True)
class TopicMembership:
    """Membership for an original item, including duplicate propagation."""

    item_id: str
    topic_id: str | None
    probability: float | None
    representative_item_id: str
    deduplication_key: tuple[str, str]


@dataclass(frozen=True, slots=True)
class TopicCluster:
    """A bounded cluster summary containing only stable item identifiers."""

    topic_id: str
    representative_item_id: str
    member_item_ids: tuple[str, ...]
    size: int


@dataclass(frozen=True, slots=True)
class TopicQuality:
    """Aggregate quality metrics and the publish decision."""

    status: TopicStatus
    reasons: tuple[str, ...]
    input_count: int
    unique_count: int
    duplicate_count: int
    duplicate_group_count: int
    cluster_count: int
    noise_count: int
    non_noise_coverage: float | None
    largest_cluster_fraction: float | None
    umap_silhouette: float | None
    raw_silhouette: float | None
    subsample_ari: float | None
    cross_seed_ari_mean: float | None
    cross_seed_ari_min: float | None

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "reasons": list(self.reasons),
            "input_count": self.input_count,
            "unique_count": self.unique_count,
            "duplicate_count": self.duplicate_count,
            "duplicate_group_count": self.duplicate_group_count,
            "cluster_count": self.cluster_count,
            "noise_count": self.noise_count,
            "non_noise_coverage": self.non_noise_coverage,
            "largest_cluster_fraction": self.largest_cluster_fraction,
            "umap_silhouette": self.umap_silhouette,
            "raw_silhouette": self.raw_silhouette,
            "subsample_ari": self.subsample_ari,
            "cross_seed_ari_mean": self.cross_seed_ari_mean,
            "cross_seed_ari_min": self.cross_seed_ari_min,
        }


@dataclass(frozen=True, slots=True)
class TopicPipelineResult:
    """Derived topic metadata with no private source payload."""

    algorithm_version: str
    parameters: TopicPipelineParameters
    status: TopicStatus
    memberships: tuple[TopicMembership, ...]
    clusters: tuple[TopicCluster, ...]
    quality: TopicQuality


def run_topic_pipeline(
    items: Iterable[TopicEmbedding],
    *,
    parameters: TopicPipelineParameters = TopicPipelineParameters(),
    compute_stability: bool = True,
) -> TopicPipelineResult:
    """Normalize, deduplicate, reduce with UMAP10, and cluster with HDBSCAN."""

    original = tuple(items)
    if not original:
        quality = _quality(
            status=TOPIC_STATUS_NOT_APPLICABLE,
            reasons=("EMPTY_INPUT",),
            input_count=0,
            unique_count=0,
            duplicate_count=0,
            duplicate_group_count=0,
            cluster_count=0,
            noise_count=0,
        )
        return _result(parameters, (), (), quality)

    ordered = tuple(sorted(original, key=_item_sort_key))
    _validate_items(ordered)
    groups = _deduplicate(ordered)
    representatives = tuple(sorted((group[0] for group in groups.values()), key=_item_sort_key))
    input_count = len(ordered)
    unique_count = len(representatives)
    duplicate_count = input_count - unique_count
    duplicate_group_count = sum(1 for group in groups.values() if len(group) > 1)
    normalized = np.asarray(
        [_l2_normalize(item.vector) for item in representatives], dtype=np.float64
    )

    if _all_identical(normalized):
        return _unassigned_result(
            ordered,
            groups,
            parameters,
            input_count=input_count,
            unique_count=unique_count,
            duplicate_count=duplicate_count,
            duplicate_group_count=duplicate_group_count,
            reason="ALL_IDENTICAL_VECTORS",
        )
    if unique_count < 5:
        return _unassigned_result(
            ordered,
            groups,
            parameters,
            input_count=input_count,
            unique_count=unique_count,
            duplicate_count=duplicate_count,
            duplicate_group_count=duplicate_group_count,
            reason="INSUFFICIENT_UNIQUE_INPUT",
        )
    if unique_count < 20:
        return _unassigned_result(
            ordered,
            groups,
            parameters,
            input_count=input_count,
            unique_count=unique_count,
            duplicate_count=duplicate_count,
            duplicate_group_count=duplicate_group_count,
            reason="INSUFFICIENT_QUALITY_SAMPLE",
        )

    try:
        reduced = _umap10(normalized, parameters)
    except (ArithmeticError, RuntimeError, TypeError, ValueError):
        return _unassigned_result(
            ordered,
            groups,
            parameters,
            input_count=input_count,
            unique_count=unique_count,
            duplicate_count=duplicate_count,
            duplicate_group_count=duplicate_group_count,
            reason="UMAP_FAILED",
            status=TOPIC_STATUS_FAILED_QUALITY,
        )
    try:
        labels, probabilities = _hdbscan(reduced, parameters)
    except (ArithmeticError, RuntimeError, TypeError, ValueError):
        return _unassigned_result(
            ordered,
            groups,
            parameters,
            input_count=input_count,
            unique_count=unique_count,
            duplicate_count=duplicate_count,
            duplicate_group_count=duplicate_group_count,
            reason="HDBSCAN_FAILED",
            status=TOPIC_STATUS_FAILED_QUALITY,
        )

    unique_labels = tuple(int(label) for label in np.unique(labels) if label >= 0)
    topic_ids = _stable_topic_ids(representatives, labels, unique_labels)
    memberships = _build_memberships(
        ordered, groups, representatives, labels, probabilities, topic_ids
    )
    clusters = _build_clusters(memberships)
    quality = _quality_from_labels(
        normalized,
        reduced,
        labels,
        parameters,
        input_count=input_count,
        unique_count=unique_count,
        duplicate_count=duplicate_count,
        duplicate_group_count=duplicate_group_count,
        compute_stability=compute_stability,
    )
    return _result(parameters, memberships, clusters, quality)


def _result(
    parameters: TopicPipelineParameters,
    memberships: tuple[TopicMembership, ...],
    clusters: tuple[TopicCluster, ...],
    quality: TopicQuality,
) -> TopicPipelineResult:
    return TopicPipelineResult(
        algorithm_version=TOPIC_ALGORITHM_VERSION,
        parameters=parameters,
        status=quality.status,
        memberships=memberships,
        clusters=clusters,
        quality=quality,
    )


def _item_sort_key(item: TopicEmbedding) -> tuple[str, str, str]:
    return (item.embedding_model_id, item.content_sha256, item.item_id)


def _validate_items(items: Sequence[TopicEmbedding]) -> None:
    model_ids = {item.embedding_model_id for item in items}
    if len(model_ids) != 1 or not next(iter(model_ids), ""):
        raise TopicInputError("topic inputs must use exactly one non-empty embedding model")
    dimensions = {len(item.vector) for item in items}
    if len(dimensions) != 1 or not next(iter(dimensions), 0):
        raise TopicInputError("topic vectors must have one non-zero dimension")
    item_ids = [item.item_id for item in items]
    if len(set(item_ids)) != len(item_ids):
        raise TopicInputError("topic item identifiers must be unique")
    for item in items:
        digest = item.content_sha256
        if (
            not item.item_id
            or len(digest) != 64
            or digest != digest.lower()
            or any(character not in hexdigits for character in digest)
        ):
            raise TopicInputError("topic item identity or content hash is invalid")
        if any(not isfinite(float(value)) for value in item.vector):
            raise TopicInputError("topic vectors must contain only finite values")


def _deduplicate(
    items: Sequence[TopicEmbedding],
) -> dict[tuple[str, str], tuple[TopicEmbedding, ...]]:
    groups: dict[tuple[str, str], list[TopicEmbedding]] = defaultdict(list)
    for item in items:
        groups[(item.embedding_model_id, item.content_sha256)].append(item)
    for key, group in groups.items():
        reference = group[0].vector
        if any(not _vectors_equal(reference, item.vector) for item in group[1:]):
            raise TopicIntegrityError(
                "content hash maps to more than one vector: "
                f"model={key[0]!r}, content_sha256={key[1]!r}"
            )
    return {
        key: tuple(sorted(group, key=lambda item: item.item_id)) for key, group in groups.items()
    }


def _vectors_equal(left: Sequence[float], right: Sequence[float]) -> bool:
    return len(left) == len(right) and all(
        float(a) == float(b) for a, b in zip(left, right, strict=True)
    )


def _l2_normalize(vector: Sequence[float]) -> tuple[float, ...]:
    norm = sqrt(sum(float(value) * float(value) for value in vector))
    if not isfinite(norm) or norm <= 0.0:
        raise TopicInputError("topic vectors must have a positive finite L2 norm")
    return tuple(float(value) / norm for value in vector)


def _all_identical(matrix: FloatMatrix) -> bool:
    return bool(np.allclose(matrix, matrix[0], rtol=1e-8, atol=1e-8))


def _umap10(matrix: FloatMatrix, parameters: TopicPipelineParameters) -> FloatMatrix:
    from umap import UMAP  # type: ignore[import-untyped]

    reducer = UMAP(
        n_components=parameters.umap_components,
        n_neighbors=min(parameters.umap_neighbors, len(matrix) - 1),
        min_dist=parameters.umap_min_dist,
        metric=parameters.metric,
        random_state=parameters.random_seed,
        transform_seed=parameters.random_seed,
        low_memory=True,
        n_jobs=1,
    )
    return np.asarray(reducer.fit_transform(matrix), dtype=np.float64)


def _hdbscan(
    matrix: FloatMatrix, parameters: TopicPipelineParameters
) -> tuple[IntVector, FloatVector]:
    from sklearn.cluster import HDBSCAN  # type: ignore[import-untyped]

    clusterer = HDBSCAN(
        min_cluster_size=parameters.hdbscan_min_cluster_size,
        min_samples=parameters.hdbscan_min_samples,
        metric="euclidean",
        cluster_selection_method="eom",
        allow_single_cluster=False,
        copy=True,
    )
    labels = np.asarray(clusterer.fit_predict(matrix), dtype=np.int64)
    probabilities = np.asarray(
        getattr(clusterer, "probabilities_", np.ones(len(matrix))), dtype=np.float64
    )
    return labels, probabilities


def _stable_topic_ids(
    representatives: Sequence[TopicEmbedding], labels: IntVector, unique_labels: Sequence[int]
) -> dict[int, str]:
    result: dict[int, str] = {}
    for label in unique_labels:
        indexes = [int(index) for index in np.flatnonzero(labels == label)]
        members = [representatives[index] for index in indexes]
        representative = min(members, key=_item_sort_key)
        digest = sha256(
            f"{representative.embedding_model_id}:{representative.content_sha256}".encode()
        ).hexdigest()[:16]
        result[label] = f"topic-{digest}"
    return result


def _build_memberships(
    ordered: Sequence[TopicEmbedding],
    groups: dict[tuple[str, str], tuple[TopicEmbedding, ...]],
    representatives: Sequence[TopicEmbedding],
    labels: IntVector,
    probabilities: FloatVector,
    topic_ids: dict[int, str],
) -> tuple[TopicMembership, ...]:
    by_key = {
        (item.embedding_model_id, item.content_sha256): (
            int(labels[index]),
            float(probabilities[index]),
        )
        for index, item in enumerate(representatives)
    }
    memberships: list[TopicMembership] = []
    for item in ordered:
        key = (item.embedding_model_id, item.content_sha256)
        label, probability = by_key[key]
        memberships.append(
            TopicMembership(
                item_id=item.item_id,
                topic_id=topic_ids.get(label),
                probability=probability if label >= 0 and isfinite(probability) else None,
                representative_item_id=groups[key][0].item_id,
                deduplication_key=key,
            )
        )
    return tuple(memberships)


def _build_clusters(memberships: Sequence[TopicMembership]) -> tuple[TopicCluster, ...]:
    by_topic: dict[str, list[TopicMembership]] = defaultdict(list)
    for membership in memberships:
        if membership.topic_id is not None:
            by_topic[membership.topic_id].append(membership)
    return tuple(
        TopicCluster(
            topic_id=topic_id,
            representative_item_id=min(
                membership.representative_item_id for membership in topic_memberships
            ),
            member_item_ids=tuple(sorted(membership.item_id for membership in topic_memberships)),
            size=len(topic_memberships),
        )
        for topic_id, topic_memberships in sorted(by_topic.items())
    )


def _unassigned_result(
    ordered: Sequence[TopicEmbedding],
    groups: dict[tuple[str, str], tuple[TopicEmbedding, ...]],
    parameters: TopicPipelineParameters,
    *,
    input_count: int,
    unique_count: int,
    duplicate_count: int,
    duplicate_group_count: int,
    reason: str,
    status: TopicStatus = TOPIC_STATUS_NOT_APPLICABLE,
) -> TopicPipelineResult:
    memberships = tuple(
        TopicMembership(
            item_id=item.item_id,
            topic_id=None,
            probability=None,
            representative_item_id=groups[(item.embedding_model_id, item.content_sha256)][
                0
            ].item_id,
            deduplication_key=(item.embedding_model_id, item.content_sha256),
        )
        for item in ordered
    )
    quality = _quality(
        status=status,
        reasons=(reason,),
        input_count=input_count,
        unique_count=unique_count,
        duplicate_count=duplicate_count,
        duplicate_group_count=duplicate_group_count,
        cluster_count=0,
        noise_count=unique_count,
        non_noise_coverage=0.0,
        largest_cluster_fraction=0.0,
    )
    return _result(parameters, memberships, (), quality)


def _quality_from_labels(
    normalized: FloatMatrix,
    reduced: FloatMatrix,
    labels: IntVector,
    parameters: TopicPipelineParameters,
    *,
    input_count: int,
    unique_count: int,
    duplicate_count: int,
    duplicate_group_count: int,
    compute_stability: bool,
) -> TopicQuality:
    from sklearn.metrics import (  # type: ignore[import-untyped]
        adjusted_rand_score,
        silhouette_score,
    )

    non_noise = labels >= 0
    noise_count = int(np.count_nonzero(~non_noise))
    cluster_labels = tuple(int(label) for label in np.unique(labels) if label >= 0)
    cluster_count = len(cluster_labels)
    non_noise_count = int(np.count_nonzero(non_noise))
    coverage = non_noise_count / unique_count
    largest = (
        max(int(np.count_nonzero(labels == label)) for label in cluster_labels) / non_noise_count
        if cluster_labels and non_noise_count
        else 0.0
    )
    umap_silhouette = _silhouette(
        reduced[non_noise], labels[non_noise], silhouette_score, metric="euclidean"
    )
    raw_silhouette = _silhouette(
        normalized[non_noise], labels[non_noise], silhouette_score, metric="cosine"
    )
    subsample_ari = _subsample_ari(reduced, labels, parameters, adjusted_rand_score)
    cross_mean, cross_min = (
        _cross_seed_ari(normalized, labels, parameters, adjusted_rand_score)
        if compute_stability
        else (None, None)
    )
    status, reasons = _quality_decision(
        cluster_count=cluster_count,
        coverage=coverage,
        largest=largest,
        umap_silhouette=umap_silhouette,
        subsample_ari=subsample_ari,
        cross_seed_ari_mean=cross_mean,
        cross_seed_ari_min=cross_min,
    )
    return _quality(
        status=status,
        reasons=reasons,
        input_count=input_count,
        unique_count=unique_count,
        duplicate_count=duplicate_count,
        duplicate_group_count=duplicate_group_count,
        cluster_count=cluster_count,
        noise_count=noise_count,
        non_noise_coverage=coverage,
        largest_cluster_fraction=largest,
        umap_silhouette=umap_silhouette,
        raw_silhouette=raw_silhouette,
        subsample_ari=subsample_ari,
        cross_seed_ari_mean=cross_mean,
        cross_seed_ari_min=cross_min,
    )


def _silhouette(
    matrix: FloatMatrix,
    labels: IntVector,
    scorer: MetricFunction,
    *,
    metric: str,
) -> float | None:
    if len(matrix) < 3 or len(np.unique(labels)) < 2:
        return None
    try:
        value = float(scorer(matrix, labels, metric=metric))
    except (ArithmeticError, ValueError):
        return None
    return value if isfinite(value) else None


def _subsample_ari(
    reduced: FloatMatrix,
    labels: IntVector,
    parameters: TopicPipelineParameters,
    scorer: MetricFunction,
) -> float | None:
    if len(reduced) < 20 or len(np.unique(labels[labels >= 0])) < 2:
        return None
    keep = max(2, round(len(reduced) * 0.8))
    rng = np.random.default_rng(parameters.random_seed)
    indexes = np.sort(rng.choice(len(reduced), size=keep, replace=False))
    try:
        sampled, _ = _hdbscan(reduced[indexes], parameters)
    except (ArithmeticError, RuntimeError, TypeError, ValueError):
        return None
    value = float(scorer(labels[indexes], sampled))
    return value if isfinite(value) else None


def _cross_seed_ari(
    normalized: FloatMatrix,
    labels: IntVector,
    parameters: TopicPipelineParameters,
    scorer: MetricFunction,
) -> tuple[float | None, float | None]:
    if len(normalized) < 20 or len(np.unique(labels[labels >= 0])) < 2:
        return None, None
    scores: list[float] = []
    seeds = (
        parameters.random_seed + 1,
        parameters.random_seed + 2,
        parameters.random_seed + 3,
    )
    for seed in seeds:
        candidate_parameters = TopicPipelineParameters(
            umap_components=parameters.umap_components,
            umap_neighbors=parameters.umap_neighbors,
            umap_min_dist=parameters.umap_min_dist,
            random_seed=seed,
            hdbscan_min_cluster_size=parameters.hdbscan_min_cluster_size,
            hdbscan_min_samples=parameters.hdbscan_min_samples,
            metric=parameters.metric,
        )
        try:
            candidate_reduced = _umap10(normalized, candidate_parameters)
            candidate, _ = _hdbscan(candidate_reduced, candidate_parameters)
        except (ArithmeticError, RuntimeError, TypeError, ValueError):
            continue
        value = float(scorer(labels, candidate))
        if isfinite(value):
            scores.append(value)
    if not scores:
        return None, None
    return sum(scores) / len(scores), min(scores)


def _quality_decision(
    *,
    cluster_count: int,
    coverage: float | None,
    largest: float | None,
    umap_silhouette: float | None,
    subsample_ari: float | None,
    cross_seed_ari_mean: float | None,
    cross_seed_ari_min: float | None,
) -> tuple[TopicStatus, tuple[str, ...]]:
    reasons: list[str] = []
    if cluster_count == 0:
        reasons.append("ALL_NOISE")
    if not 5 <= cluster_count <= 40:
        reasons.append("CLUSTER_COUNT_OUT_OF_RANGE")
    if coverage is None or not isfinite(coverage) or coverage < 0.75:
        reasons.append("LOW_NON_NOISE_COVERAGE")
    if largest is None or not isfinite(largest) or largest > 0.60:
        reasons.append("GIANT_CLUSTER")
    if umap_silhouette is None or not isfinite(umap_silhouette) or umap_silhouette < 0.40:
        reasons.append("LOW_OR_UNDEFINED_SILHOUETTE")
    if subsample_ari is None or not isfinite(subsample_ari) or subsample_ari < 0.75:
        reasons.append("LOW_OR_UNDEFINED_SUBSAMPLE_ARI")
    if (
        cross_seed_ari_mean is None
        or not isfinite(cross_seed_ari_mean)
        or cross_seed_ari_mean < 0.75
    ):
        reasons.append("LOW_OR_UNDEFINED_CROSS_SEED_ARI_MEAN")
    if cross_seed_ari_min is None or not isfinite(cross_seed_ari_min) or cross_seed_ari_min < 0.65:
        reasons.append("LOW_OR_UNDEFINED_CROSS_SEED_ARI_MIN")
    status = TOPIC_STATUS_READY if not reasons else TOPIC_STATUS_FAILED_QUALITY
    return status, tuple(reasons)


def _quality(
    *,
    status: TopicStatus,
    reasons: tuple[str, ...],
    input_count: int,
    unique_count: int,
    duplicate_count: int,
    duplicate_group_count: int,
    cluster_count: int,
    noise_count: int,
    non_noise_coverage: float | None = None,
    largest_cluster_fraction: float | None = None,
    umap_silhouette: float | None = None,
    raw_silhouette: float | None = None,
    subsample_ari: float | None = None,
    cross_seed_ari_mean: float | None = None,
    cross_seed_ari_min: float | None = None,
) -> TopicQuality:
    return TopicQuality(
        status=status,
        reasons=reasons,
        input_count=input_count,
        unique_count=unique_count,
        duplicate_count=duplicate_count,
        duplicate_group_count=duplicate_group_count,
        cluster_count=cluster_count,
        noise_count=noise_count,
        non_noise_coverage=non_noise_coverage,
        largest_cluster_fraction=largest_cluster_fraction,
        umap_silhouette=umap_silhouette,
        raw_silhouette=raw_silhouette,
        subsample_ari=subsample_ari,
        cross_seed_ari_mean=cross_seed_ari_mean,
        cross_seed_ari_min=cross_seed_ari_min,
    )


__all__ = [
    "TOPIC_ALGORITHM_VERSION",
    "TOPIC_STATUS_FAILED_QUALITY",
    "TOPIC_STATUS_NOT_APPLICABLE",
    "TOPIC_STATUS_READY",
    "TopicCluster",
    "TopicEmbedding",
    "TopicInputError",
    "TopicIntegrityError",
    "TopicMembership",
    "TopicPipelineError",
    "TopicPipelineParameters",
    "TopicPipelineResult",
    "TopicQuality",
    "run_topic_pipeline",
]
