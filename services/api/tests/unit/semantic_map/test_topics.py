from __future__ import annotations

from dataclasses import replace
from hashlib import sha256

import numpy as np
import pytest

import study_agent.modules.semantic_map.topics as topics
from study_agent.modules.semantic_map.topics import (
    TOPIC_STATUS_FAILED_QUALITY,
    TOPIC_STATUS_NOT_APPLICABLE,
    TOPIC_STATUS_READY,
    TopicEmbedding,
    TopicInputError,
    TopicIntegrityError,
    run_topic_pipeline,
)


def _hash(label: str) -> str:
    return sha256(label.encode()).hexdigest()


def _item(
    item_id: str,
    label: str,
    vector: tuple[float, ...],
    *,
    model: str = "model-a",
) -> TopicEmbedding:
    return TopicEmbedding(
        item_id=item_id,
        embedding_model_id=model,
        content_sha256=_hash(label),
        vector=vector,
    )


def _synthetic_items() -> list[TopicEmbedding]:
    rows: list[TopicEmbedding] = []
    for group in range(5):
        for index in range(4):
            vector = [0.0] * 8
            vector[group] = 1.0
            vector[(group + 1) % 8] = 0.01 * index
            rows.append(_item(f"g-{group}-{index:02d}", f"g-{group}-{index}", tuple(vector)))
    return rows


def _patch_deterministic_clusterer(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_umap(matrix: np.ndarray, _parameters: object) -> np.ndarray:
        return np.asarray(matrix, dtype=np.float64)

    def fake_hdbscan(matrix: np.ndarray, _parameters: object) -> tuple[np.ndarray, np.ndarray]:
        labels = np.argmax(matrix[:, :5], axis=1).astype(np.int64)
        return labels, np.ones(len(matrix), dtype=np.float64)

    monkeypatch.setattr(topics, "_umap10", fake_umap)
    monkeypatch.setattr(topics, "_hdbscan", fake_hdbscan)


def test_topic_pipeline_is_order_independent_and_reproducible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_deterministic_clusterer(monkeypatch)
    items = _synthetic_items()
    first = run_topic_pipeline(items, compute_stability=True)
    second = run_topic_pipeline(list(reversed(items)), compute_stability=True)

    assert first.status == TOPIC_STATUS_READY
    assert second.status == TOPIC_STATUS_READY
    assert first.parameters.as_dict()["umap_components"] == 10
    assert first.quality.as_dict() == second.quality.as_dict()
    assert {membership.item_id: membership.topic_id for membership in first.memberships} == {
        membership.item_id: membership.topic_id for membership in second.memberships
    }
    assert first.clusters == second.clusters


def test_duplicate_membership_propagates_without_reclustering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_deterministic_clusterer(monkeypatch)
    items = _synthetic_items()
    duplicate = replace(items[0], item_id="g-0-duplicate")
    result = run_topic_pipeline([*items, duplicate], compute_stability=True)

    memberships = {membership.item_id: membership for membership in result.memberships}
    assert result.quality.input_count == 21
    assert result.quality.unique_count == 20
    assert result.quality.duplicate_count == 1
    assert result.quality.duplicate_group_count == 1
    assert memberships["g-0-duplicate"].topic_id == memberships["g-0-00"].topic_id
    assert memberships["g-0-duplicate"].representative_item_id == "g-0-00"
    assert result.quality.status == TOPIC_STATUS_READY


def test_small_empty_and_identical_inputs_are_not_applicable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_deterministic_clusterer(monkeypatch)
    assert run_topic_pipeline([]).status == TOPIC_STATUS_NOT_APPLICABLE

    tiny = [_item(str(index), f"tiny-{index}", (1.0, float(index))) for index in range(4)]
    tiny_result = run_topic_pipeline(tiny)
    assert tiny_result.status == TOPIC_STATUS_NOT_APPLICABLE
    assert "INSUFFICIENT_UNIQUE_INPUT" in tiny_result.quality.reasons

    identical = [
        _item(
            str(index),
            f"same-{index}",
            (1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        )
        for index in range(20)
    ]
    identical_result = run_topic_pipeline(identical)
    assert identical_result.status == TOPIC_STATUS_NOT_APPLICABLE
    assert identical_result.quality.reasons == ("ALL_IDENTICAL_VECTORS",)


def test_quality_failure_is_not_published(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_deterministic_clusterer(monkeypatch)

    def all_noise(matrix: np.ndarray, _parameters: object) -> tuple[np.ndarray, np.ndarray]:
        return np.full(len(matrix), -1, dtype=np.int64), np.zeros(len(matrix), dtype=np.float64)

    monkeypatch.setattr(topics, "_hdbscan", all_noise)
    result = run_topic_pipeline(_synthetic_items(), compute_stability=False)

    assert result.status == TOPIC_STATUS_FAILED_QUALITY
    assert result.quality.reasons == (
        "ALL_NOISE",
        "CLUSTER_COUNT_OUT_OF_RANGE",
        "LOW_NON_NOISE_COVERAGE",
        "LOW_OR_UNDEFINED_SILHOUETTE",
        "LOW_OR_UNDEFINED_SUBSAMPLE_ARI",
        "LOW_OR_UNDEFINED_CROSS_SEED_ARI_MEAN",
        "LOW_OR_UNDEFINED_CROSS_SEED_ARI_MIN",
    )
    assert all(membership.topic_id is None for membership in result.memberships)


def test_non_finite_and_invalid_dimensions_fail_closed() -> None:
    with pytest.raises(TopicInputError, match="finite"):
        run_topic_pipeline([_item("nan", "nan", (float("nan"), 1.0))])
    with pytest.raises(TopicInputError, match="one non-zero dimension"):
        run_topic_pipeline([_item("one", "one", ())])
    with pytest.raises(TopicInputError, match="exactly one"):
        run_topic_pipeline(
            [
                _item("a", "a", (1.0, 0.0)),
                _item("b", "b", (0.0, 1.0), model="model-b"),
            ]
        )


def test_same_hash_with_different_vectors_is_an_integrity_error() -> None:
    first = _item("first", "same", (1.0, 0.0))
    second = replace(first, item_id="second", vector=(0.0, 1.0))

    with pytest.raises(TopicIntegrityError, match="more than one vector"):
        run_topic_pipeline([first, second])


def test_parameters_reject_umap_two_and_non_cosine_topics() -> None:
    with pytest.raises(TopicInputError, match="UMAP10"):
        topics.TopicPipelineParameters(umap_components=2)
    with pytest.raises(TopicInputError, match="cosine"):
        topics.TopicPipelineParameters(metric="euclidean")
