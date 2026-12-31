"""Хранилище состояния: libSQL (локальный файл) или Turso (по HTTP)."""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import libsql_client

from ..models import Article, SourceConfig, Story

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _resolve_url(url: str) -> str:
    """Нормализовать URL подключения.

    libsql:// переводим в https://: libsql-client тогда использует HTTP-протокол
    Hrana (v1/execute, v1/batch), а не WebSocket. Актуальный Turso отклоняет
    WebSocket-рукопожатие старого libsql-client (hrana2) с HTTP 400, а HTTP API
    работает и для разовых CLI-запросов надёжнее.
    Для file:-URL сделать путь абсолютным и создать каталог.
    """
    if url.startswith("libsql://"):
        return "https://" + url[len("libsql://") :]
    if not url.startswith("file:") or url.startswith("file://"):
        return url
    raw = url[len("file:") :]
    path = Path(raw)
    if not path.is_absolute():
        path = Path.cwd() / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return f"file:{path}"


def _split_schema(sql: str) -> list[str]:
    lines = [line for line in sql.splitlines() if not line.strip().startswith("--")]
    cleaned = "\n".join(lines)
    return [stmt.strip() for stmt in cleaned.split(";") if stmt.strip()]


class Store:
    """Синхронное хранилище поверх libsql_client.

    Один и тот же код работает с локальным файлом (file:data/tikholenta.db)
    и с Turso (libsql://... или https://... + auth_token).
    """

    def __init__(self, url: str | None = None, auth_token: str | None = None):
        raw = url or os.environ.get("TURSO_DATABASE_URL") or "file:data/tikholenta.db"
        self.url = _resolve_url(raw)
        token = auth_token if auth_token is not None else os.environ.get("TURSO_AUTH_TOKEN")
        self._client = libsql_client.create_client_sync(self.url, auth_token=token)
        self._schema_cache: list[str] | None = None

    def close(self) -> None:
        self._client.close()

    # ------------------------------------------------------------------ utils
    def _execute(self, sql: str, args: list[Any] | None = None) -> list[tuple[Any, ...]]:
        result = self._client.execute(sql, args or [])
        return [tuple(row) for row in result.rows]

    def migrate(self) -> None:
        if self._schema_cache is None:
            self._schema_cache = _split_schema(SCHEMA_PATH.read_text(encoding="utf-8"))
        for statement in self._schema_cache:
            self._client.execute(statement)

    # --------------------------------------------------------------- kv/offset
    def kv_set(self, key: str, value: Any) -> None:
        self._execute(
            "INSERT INTO kv_state (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            [key, str(value), utcnow_iso()],
        )

    def kv_get(self, key: str, default: Any = None) -> Any:
        rows = self._execute("SELECT value FROM kv_state WHERE key = ?", [key])
        return rows[0][0] if rows else default

    def get_offset(self) -> int | None:
        value = self.kv_get("tg_offset")
        return int(value) if value is not None else None

    def set_offset(self, offset: int) -> None:
        self.kv_set("tg_offset", str(int(offset)))

    # -------------------------------------------------------------- updates
    def is_update_processed(self, update_id: int) -> bool:
        rows = self._execute("SELECT 1 FROM processed_updates WHERE update_id = ?", [int(update_id)])
        return bool(rows)

    def mark_update_processed(self, update_id: int) -> None:
        self._execute(
            "INSERT OR IGNORE INTO processed_updates (update_id, processed_at) VALUES (?, ?)",
            [int(update_id), utcnow_iso()],
        )

    # ---------------------------------------------------------------- leases
    def acquire_lease(self, name: str, owner: str, ttl_seconds: float = 300.0) -> bool:
        now = time.time()
        rows = self._execute("SELECT owner, expires_at FROM leases WHERE name = ?", [name])
        if rows:
            current_owner, expires_at = rows[0][0], float(rows[0][1])
            if expires_at > now and current_owner != owner:
                return False
        self._execute(
            "INSERT INTO leases (name, owner, expires_at) VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET owner = excluded.owner, expires_at = excluded.expires_at",
            [name, owner, now + ttl_seconds],
        )
        return True

    def release_lease(self, name: str, owner: str) -> None:
        self._execute("DELETE FROM leases WHERE name = ? AND owner = ?", [name, owner])

    # -------------------------------------------------------------- budgets
    def record_provider_usage(self, day: str, provider: str, amount: int = 1) -> None:
        self._execute(
            "INSERT INTO provider_usage (day, provider, used) VALUES (?, ?, ?) "
            "ON CONFLICT(day, provider) DO UPDATE SET used = used + excluded.used",
            [day, provider, int(amount)],
        )

    def get_provider_usage(self, day: str, provider: str) -> int:
        rows = self._execute("SELECT used FROM provider_usage WHERE day = ? AND provider = ?", [day, provider])
        return int(rows[0][0]) if rows else 0

    # -------------------------------------------------------------- sources
    _UPSERT_SOURCE_SQL = (
        "INSERT INTO sources (id, name, rss_url, domain, tier, active) VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET name = excluded.name, rss_url = excluded.rss_url, "
        "domain = excluded.domain, tier = excluded.tier, active = excluded.active"
    )

    def save_source(self, source: SourceConfig) -> None:
        self._execute(*self._source_stmt(source))

    def _source_stmt(self, source: SourceConfig) -> tuple[str, list[Any]]:
        return (
            self._UPSERT_SOURCE_SQL,
            [source.id, source.name, source.rss, source.domain, source.tier.value, int(source.active)],
        )

    def save_source_batch(self, sources: list[SourceConfig]) -> None:
        if sources:
            self._client.batch([self._source_stmt(source) for source in sources])

    # -------------------------------------------------------------- articles
    _INSERT_ARTICLE_SQL = (
        "INSERT INTO articles (id, source_id, url, title, summary, published_at, fetched_at, content_hash) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING"
    )

    def _article_stmt(self, article: Article) -> tuple[str, list[Any]]:
        return (
            self._INSERT_ARTICLE_SQL,
            [
                article.id,
                article.source_id,
                article.url,
                article.title,
                article.summary,
                article.published_at.isoformat() if article.published_at else None,
                article.fetched_at.isoformat(),
                article.content_hash,
            ],
        )

    def save_article(self, article: Article) -> None:
        self._execute(*self._article_stmt(article))

    def save_articles(self, articles: list[Article], *, chunk_size: int = 100) -> None:
        """Сохранить пачку статей одним batch-запросом на каждые chunk_size.

        На Turso каждый отдельный execute — сетевой round-trip; для сотен статей
        это минуты вместо секунд. ON CONFLICT DO NOTHING делает вставку идемпотентной.
        """
        stmts = [self._article_stmt(article) for article in articles]
        for start in range(0, len(stmts), chunk_size):
            self._client.batch(stmts[start : start + chunk_size])

    def count_articles(self) -> int:
        rows = self._execute("SELECT COUNT(*) FROM articles")
        return int(rows[0][0]) if rows else 0

    # ---------------------------------------------------------------- stories
    def save_story(self, story: Story, similarities: dict[str, float] | None = None) -> None:
        self._execute(
            "INSERT INTO stories (id, title, status, verification, importance, created_at, last_seen_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET title = excluded.title, status = excluded.status, "
            "verification = excluded.verification, importance = excluded.importance, last_seen_at = excluded.last_seen_at",
            [
                story.id,
                story.title,
                story.status,
                story.verification,
                story.importance,
                story.created_at.isoformat(),
                story.last_seen_at.isoformat(),
            ],
        )
        sims = similarities or {}
        for article_id in story.article_ids:
            self._execute(
                "INSERT OR IGNORE INTO story_articles (story_id, article_id, similarity) VALUES (?, ?, ?)",
                [story.id, article_id, sims.get(article_id)],
            )

    # ------------------------------------------------------------------- jobs
    def enqueue_job(self, kind: str, payload: dict[str, Any]) -> str:
        job_id = uuid.uuid4().hex
        now = utcnow_iso()
        self._execute(
            "INSERT INTO jobs (id, kind, payload_json, status, created_at, updated_at) VALUES (?, ?, ?, 'pending', ?, ?)",
            [job_id, kind, json.dumps(payload, ensure_ascii=False), now, now],
        )
        return job_id

    def claim_jobs(self, kind: str, *, limit: int = 1, lease_seconds: float = 120.0) -> list[dict[str, Any]]:
        now = time.time()
        rows = self._execute(
            "SELECT id, payload_json FROM jobs WHERE kind = ? AND status = 'pending' ORDER BY rowid LIMIT ?",
            [kind, int(limit)],
        )
        claimed: list[dict[str, Any]] = []
        for job_id, payload_json in rows:
            self._execute(
                "UPDATE jobs SET status = 'processing', lease_until = ?, attempts = attempts + 1, updated_at = ? "
                "WHERE id = ? AND status = 'pending'",
                [now + lease_seconds, utcnow_iso(), job_id],
            )
            claimed.append({"id": job_id, "kind": kind, "payload": json.loads(payload_json)})
        return claimed

    def finish_job(self, job_id: str, *, status: str = "done") -> None:
        self._execute(
            "UPDATE jobs SET status = ?, lease_until = NULL, updated_at = ? WHERE id = ?",
            [status, utcnow_iso(), job_id],
        )
