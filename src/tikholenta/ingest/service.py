"""Оркестрация ингеста: параллельная загрузка лент, ретраи, сохранение в БД."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from ..models import Article, SourceConfig
from ..sources import load_sources
from ..storage.store import Store
from .rss import USER_AGENT, fetch_source


@dataclass
class IngestResult:
    articles: int = 0
    sources_total: int = 0
    sources_ok: int = 0
    errors: list[str] = field(default_factory=list)


def fetch_with_retry(
    client: httpx.Client,
    source: SourceConfig,
    *,
    attempts: int = 2,
    retry_delay: float = 1.5,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Article]:
    """Скачать ленту с повтором: на нестабильной сети бывают ReadTimeout."""
    last_exc: Exception | None = None
    for attempt in range(max(1, attempts)):
        try:
            return fetch_source(client, source)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt + 1 < attempts:
                sleep(retry_delay)
    assert last_exc is not None
    raise last_exc


def ingest_all(
    store: Store | None,
    *,
    sources_path: str | None = None,
    sources: list[SourceConfig] | None = None,
    max_workers: int = 4,
    attempts: int = 2,
    log: Callable[[str], Any] = print,
) -> IngestResult:
    """Загрузить все активные RSS-ленты и (если передан store) сохранить статьи.

    Ленты качаются параллельно, результаты обрабатываются в порядке конфига,
    чтобы вывод был предсказуемым. Ошибка одного источника не валит остальные.
    """
    if sources is None:
        sources = load_sources(sources_path)
    active = [source for source in sources if source.active]
    result = IngestResult(sources_total=len(active))
    if store is not None:
        store.save_source_batch(sources)
    if not active:
        return result

    with httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=30.0) as client:
        with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(active)))) as pool:
            futures = {
                source.id: pool.submit(fetch_with_retry, client, source, attempts=attempts)
                for source in active
            }
            for source in active:
                try:
                    articles = futures[source.id].result()
                except Exception as exc:  # noqa: BLE001
                    message = f"{source.id:12s} ошибка: {type(exc).__name__}: {exc}"
                    result.errors.append(message)
                    log(message)
                    continue
                result.sources_ok += 1
                result.articles += len(articles)
                log(f"{source.id:12s} {len(articles):4d} статей")
                if store is not None:
                    store.save_articles(articles)
    if store is not None:
        log(f"Всего статей в базе: {store.count_articles()}")
    return result
