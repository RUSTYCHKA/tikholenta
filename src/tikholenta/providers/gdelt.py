"""GDELT DOC 2.0 API — бесплатный, но нестабильный внешний источник упоминаний."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Callable

import httpx

from ..models import EvidenceItem
from .common import USER_AGENT

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"


class GdeltError(RuntimeError):
    pass


class GdeltClient:
    """Клиент GDELT с троттлингом (GDELT просит не чаще 1 запроса в 5 секунд)."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        min_interval: float = 6.0,
        max_retries: int = 3,
        timeout: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._own_client = client is None
        self.client = client or httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=timeout)
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.timeout = timeout
        self._sleep = sleep
        self._last_request_at: float | None = None

    def close(self) -> None:
        if self._own_client:
            self.client.close()

    def _throttle(self) -> None:
        if self._last_request_at is not None:
            wait = self.min_interval - (time.monotonic() - self._last_request_at)
            if wait > 0:
                self._sleep(wait)
        self._last_request_at = time.monotonic()

    def search(
        self,
        query: str,
        *,
        max_records: int = 20,
        timespan: str = "3d",
        mode: str = "artlist",
        sort: str = "datedesc",
    ) -> list[EvidenceItem]:
        params = {
            "query": query,
            "mode": mode,
            "maxrecords": max_records,
            "format": "json",
            "timespan": timespan,
            "sort": sort,
        }
        last_error = "неизвестная ошибка"
        for attempt in range(1, self.max_retries + 1):
            self._throttle()
            try:
                response = self.client.get(GDELT_URL, params=params, timeout=self.timeout)
            except httpx.TransportError as exc:  # таймауты, обрывы соединения и т.п.
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if response.status_code == 429:
                last_error = "HTTP 429: слишком частые запросы"
                continue
            if response.status_code != 200:
                raise GdeltError(f"GDELT HTTP {response.status_code}: {response.text[:160]}")
            body = response.text.strip()
            if not body:
                return []
            try:
                data = json.loads(body)
            except json.JSONDecodeError as exc:
                raise GdeltError(f"GDELT вернул не JSON: {body[:160]}") from exc
            return parse_gdelt_articles(data)
        raise GdeltError(f"GDELT не ответил после {self.max_retries} попыток: {last_error}")


def parse_gdelt_articles(data: dict) -> list[EvidenceItem]:
    items: list[EvidenceItem] = []
    for raw in data.get("articles", []) or []:
        title = (raw.get("title") or "").strip()
        url = (raw.get("url") or "").strip()
        if not title or not url:
            continue
        domain = (raw.get("domain") or "").strip().lower().removeprefix("www.")
        items.append(
            EvidenceItem(
                provider="gdelt",
                title=title,
                url=url,
                source=domain,
                domain=domain,
                published_at=_parse_seendate(raw.get("seendate")),
            )
        )
    return items


def _parse_seendate(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
