"""Ингест RSS: загрузка, нормализация, стабильные id."""
from __future__ import annotations

import calendar
import hashlib
import html
import re
from datetime import datetime, timezone

import feedparser
import httpx

from ..models import Article, SourceConfig

USER_AGENT = "Mozilla/5.0 (compatible; TikholentaBot/0.1; +https://github.com/)"

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    text = html.unescape(text)
    text = _TAG_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def _entry_datetime(entry: dict) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                return datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc)
            except (OverflowError, ValueError, TypeError):
                continue
    return None


def article_id(url: str, title: str, source_id: str) -> str:
    raw = url or f"{source_id}|{title}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def content_hash(title: str, summary: str) -> str:
    return hashlib.sha1(f"{title}\n{summary}".encode("utf-8")).hexdigest()[:24]


def parse_feed(
    content: bytes | str,
    source: SourceConfig,
    *,
    fetched_at: datetime | None = None,
) -> list[Article]:
    """Разобрать RSS/Atom-ленту в список Article."""
    parsed = feedparser.parse(content)
    now = fetched_at or datetime.now(timezone.utc)
    articles: list[Article] = []
    seen_ids: set[str] = set()
    for entry in parsed.entries:
        title = strip_html(entry.get("title"))
        if not title:
            continue
        link = (entry.get("link") or "").strip()
        summary = strip_html(entry.get("summary") or entry.get("description") or "")
        art_id = article_id(link, title, source.id)
        if art_id in seen_ids:
            continue
        seen_ids.add(art_id)
        articles.append(
            Article(
                id=art_id,
                source_id=source.id,
                source_name=source.name,
                domain=source.domain,
                tier=source.tier,
                url=link,
                title=title,
                summary=summary,
                published_at=_entry_datetime(entry),
                fetched_at=now,
                content_hash=content_hash(title, summary),
            )
        )
    return articles


def fetch_source(
    client: httpx.Client,
    source: SourceConfig,
    *,
    timeout: float = 25.0,
) -> list[Article]:
    """Скачать и разобрать одну RSS-ленту."""
    response = client.get(source.rss, timeout=timeout)
    response.raise_for_status()
    return parse_feed(response.content, source)


def article_text(article: Article, *, max_summary: int = 280) -> str:
    """Текст для эмбеддинга/сравнения: заголовок + начало анонса."""
    summary = _WS_RE.sub(" ", article.summary).strip()[:max_summary]
    return f"{article.title}. {summary}" if summary else article.title
