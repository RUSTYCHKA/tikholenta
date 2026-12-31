import numpy as np

from tikholenta.cluster import cluster_embeddings, normalize_rows


def test_similar_vectors_merge() -> None:
    vectors = np.array([[1, 0, 0], [0.95, 0.05, 0], [0, 1, 0], [0, 0, 1]], dtype=float)
    clusters = cluster_embeddings(vectors, threshold=0.8)
    assert sorted(sorted(c) for c in clusters) == [[0, 1], [2], [3]]


def test_zero_vectors_do_not_crash() -> None:
    vectors = np.zeros((3, 4))
    clusters = cluster_embeddings(vectors, threshold=0.5)
    assert len(clusters) == 3
    assert normalize_rows(np.zeros((1, 3))).sum() == 0


def test_time_gap_splits_clusters() -> None:
    vectors = np.array([[1, 0], [1, 0]], dtype=float)
    same_day = cluster_embeddings(vectors, threshold=0.9, timestamps=[0.0, 3600.0], max_gap_hours=24)
    assert len(same_day) == 1

    far_apart = cluster_embeddings(vectors, threshold=0.9, timestamps=[0.0, 100 * 3600.0], max_gap_hours=24)
    assert len(far_apart) == 2


def test_empty_input() -> None:
    assert cluster_embeddings(np.zeros((0, 8)), threshold=0.5) == []
