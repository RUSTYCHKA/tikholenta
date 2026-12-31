"""Диагностика качества кластеризации на реальных данных: разные стратегии связи."""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import httpx
import numpy as np
from fastembed import TextEmbedding

from tikholenta.cluster import normalize_rows
from tikholenta.ingest.rss import USER_AGENT, article_text, fetch_source
from tikholenta.sources import load_sources

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


def cluster_single_link(v, threshold):
    sims = v @ v.T
    clusters: list[list[int]] = []
    for i in range(len(v)):
        best, best_sim = -1, -1.0
        for c, members in enumerate(clusters):
            s = float(np.max(sims[i, members]))
            if s > best_sim:
                best, best_sim = c, s
        if best >= 0 and best_sim >= threshold:
            clusters[best].append(i)
        else:
            clusters.append([i])
    return clusters


def cluster_average_link(v, threshold):
    sims = v @ v.T
    clusters: list[list[int]] = []
    for i in range(len(v)):
        best, best_sim = -1, -1.0
        for c, members in enumerate(clusters):
            s = float(np.mean(sims[i, members]))
            if s > best_sim:
                best, best_sim = c, s
        if best >= 0 and best_sim >= threshold:
            clusters[best].append(i)
        else:
            clusters.append([i])
    return clusters


def cluster_complete_link(v, threshold):
    sims = v @ v.T
    clusters: list[list[int]] = []
    for i in range(len(v)):
        best, best_sim = -1, -1.0
        for c, members in enumerate(clusters):
            s = float(np.mean(sims[i, members]))
            mn = float(np.min(sims[i, members]))
            if mn >= threshold and s > best_sim:
                best, best_sim = c, s
        if best >= 0:
            clusters[best].append(i)
        else:
            clusters.append([i])
    return clusters


def cluster_centroid(v, threshold):
    clusters: list[list[int]] = []
    centroids: list[np.ndarray] = []
    for i in range(len(v)):
        if not clusters:
            clusters.append([i]); centroids.append(v[i].copy()); continue
        C = np.stack(centroids)
        sims = C @ v[i]
        best = int(np.argmax(sims))
        if float(sims[best]) >= threshold:
            clusters[best].append(i)
            members = v[clusters[best]]
            c = members.mean(axis=0)
            centroids[best] = c / (np.linalg.norm(c) or 1.0)
        else:
            clusters.append([i]); centroids.append(v[i].copy())
    return clusters


def stats(name, articles, clusters):
    multi = [c for c in clusters if len({articles[i].source_id for i in c}) >= 2]
    sizes = sorted((len(c) for c in clusters), reverse=True)
    print(f"{name:26s} clusters={len(clusters):4d} multi={len(multi):3d} max_size={sizes[0]:3d} sizes>=10={sum(1 for s in sizes if s >= 10)}")
    return multi


def show_examples(articles, clusters, label, limit=3):
    multi = [c for c in clusters if len({articles[i].source_id for i in c}) >= 2]
    multi.sort(key=lambda c: -len(c))
    print(f"\n--- {label}: top multi-source clusters ---")
    for c in multi[:limit]:
        print(f"  sources={sorted({articles[i].source_id for i in c})} size={len(c)}")
        for i in c[:7]:
            a = articles[i]
            print(f"    [{a.source_id}] {a.title[:95]} | {a.summary[:60]!r}")


def main():
    client = httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=30)
    articles = []
    for source in load_sources(ROOT / "config" / "sources.yaml"):
        items = fetch_source(client, source)
        articles.extend(items)
    print("articles:", len(articles), "| with summary:", sum(1 for a in articles if a.summary))

    model = TextEmbedding(model_name=MODEL)
    texts = [article_text(a) for a in articles]
    v = normalize_rows(np.array(list(model.embed(texts)), dtype=np.float32))
    print("embedded", v.shape)

    for threshold in (0.65, 0.70, 0.75):
        print(f"\n================ threshold {threshold} ================")
        variants = {
            "single_link": cluster_single_link(v, threshold),
            "average_link": cluster_average_link(v, threshold),
            "complete_link": cluster_complete_link(v, threshold),
            "centroid": cluster_centroid(v, threshold),
        }
        for name, clusters in variants.items():
            stats(name, articles, clusters)
        show_examples(articles, variants["centroid"], f"centroid {threshold}", limit=2)
        show_examples(articles, variants["complete_link"], f"complete_link {threshold}", limit=2)


if __name__ == "__main__":
    main()
