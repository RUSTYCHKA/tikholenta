"""Кластеризация новостей в сюжеты по эмбеддингам."""
from __future__ import annotations

from typing import Literal

import numpy as np

Linkage = Literal["single", "average", "complete"]


def normalize_rows(vectors: np.ndarray) -> np.ndarray:
    """L2-нормировать строки матрицы (нулевые векторы остаются нулевыми)."""
    v = np.asarray(vectors, dtype=np.float32)
    if v.ndim == 1:
        v = v.reshape(1, -1)
    norms = np.linalg.norm(v, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return v / norms


def cluster_embeddings(
    embeddings: np.ndarray,
    *,
    threshold: float = 0.75,
    linkage: Linkage = "complete",
    timestamps: list[float | None] | None = None,
    max_gap_hours: float | None = None,
) -> list[list[int]]:
    """Жадная кластеризация по косинусной близости эмбеддингов.

    linkage:
    - "single": статья попадает в кластер, если близка ХОТЯ БЫ К ОДНОМУ участнику.
      Быстро, но даёт цепочки и склеивает разные события (проверено на 850+ новостях).
    - "average": близость к среднему по кластеру >= threshold.
    - "complete": близка КО ВСЕМ участникам (минимум >= threshold) — не даёт
      цепочек; рабочий режим по умолчанию.

    max_gap_hours ограничивает разброс по времени внутри кластера.
    """
    n = len(embeddings)
    if n == 0:
        return []
    v = normalize_rows(np.asarray(embeddings, dtype=np.float32))
    sims = v @ v.T
    if timestamps is None:
        order = list(range(n))
    else:
        if len(timestamps) != n:
            raise ValueError("timestamps length must match embeddings")
        order = sorted(range(n), key=lambda i: (timestamps[i] is None, timestamps[i] or 0.0))

    gap_seconds = max_gap_hours * 3600.0 if max_gap_hours is not None else None
    clusters: list[list[int]] = []
    cluster_max_ts: list[float | None] = []

    for i in order:
        ts = timestamps[i] if timestamps is not None else None
        best_cluster = -1
        best_score = -1.0
        for c_idx, members in enumerate(clusters):
            if gap_seconds is not None and ts is not None:
                max_ts = cluster_max_ts[c_idx]
                if max_ts is not None and abs(ts - max_ts) > gap_seconds:
                    continue
            member_sims = sims[i, members]
            if linkage == "single":
                score = float(np.max(member_sims))
                fits = score >= threshold
            elif linkage == "average":
                score = float(np.mean(member_sims))
                fits = score >= threshold
            else:  # complete
                score = float(np.mean(member_sims))
                fits = float(np.min(member_sims)) >= threshold
            if fits and score > best_score:
                best_score = score
                best_cluster = c_idx
        if best_cluster >= 0:
            clusters[best_cluster].append(i)
            if ts is not None:
                prev = cluster_max_ts[best_cluster]
                cluster_max_ts[best_cluster] = ts if prev is None else max(prev, ts)
        else:
            clusters.append([i])
            cluster_max_ts.append(ts)

    return [sorted(cluster) for cluster in clusters]
