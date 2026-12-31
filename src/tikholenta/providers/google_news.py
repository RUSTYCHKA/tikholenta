"""Google News RSS search — бесплатный внешний источник упоминаний для проверки."""
from __future__ import annotations

import calendar
from datetime import datetime, timezone

import feedparser
import httpx

from ..models import EvidenceItem
from ..sources import normalize_domain
from .common import USER_AGENT, feed_datetime

SEARCH_URL = "https://news.google.com/rss/search"


class GoogleNewsProvider:
    """Поиск по Google News через RSS (без API-ключа)."""

    name = "google_news"

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        hl: str = "ru",
        gl: str = "RU",
        ceid: str = "RU:ru",
        timeout: float = 20.0,
    ):
        self._own_client = client is None
        self.client = client or httpx.Client(
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
            timeout=timeout,
        )
        self.hl, self.gl, self.ceid = hl, gl, ceid
        self.timeout = timeout

    def close(self) -> None:
        if self._own_client:
            self.client.close()

    def search(self, query: str, *, max_items: int = 20) -> list[EvidenceItem]:
        response = self.client.get(
            SEARCH_URL,
            params={"q": query, "hl": self.hl, "gl": self.gl, "ceid": self.ceid},
            timeout=self.timeout,
        )
        response.raise_for_status()
        return parse_google_news_rss(response.content, max_items=max_items)


def parse_google_news_rss(content: bytes | str, *, max_items: int = 20) -> list[EvidenceItem]:
    feed = feedparser.parse(content)
    items: list[EvidenceItem] = []
    for entry in feed.entries[:max_items]:
        source = entry.get("source")
        source_name = ""
        href = ""
        if isinstance(source, dict):
            source_name = source.get("title") or ""
            href = source.get("href") or ""
        title = (entry.get("title") or "").strip()
        if source_name and title.endswith(" - " + source_name):
            title = title[: -(len(source_name) + 3)].strip()
        domain = normalize_domain(href) if href else "news.google.com"
        published = feed_datetime(entry)
        items.append(
            EvidenceItem(
                provider="google_news",
                title=title,
                url=(entry.get("link") or "").strip(),
                source=source_name or domain,
                domain=domain,
                published_at=published,
            )
        )
    return items
