"""Общие помощники для RSS/провайдеров."""
from __future__ import annotations

import calendar
from datetime import datetime, timezone

USER_AGENT = "Mozilla/5.0 (compatible; TikholentaBot/0.1; +https://github.com/)"


def feed_datetime(entry: dict) -> datetime | None:
    """Дата записи RSS (feedparser) в UTC."""
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                return datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc)
            except (OverflowError, ValueError, TypeError):
                continue
    return None
