"""CLI Тихоленты: миграции, ингест RSS, один шаг long polling."""
from __future__ import annotations

import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from .bot.handlers import make_demo_handler
from .bot.polling import PollingRunner
from .ingest.rss import USER_AGENT, fetch_source
from .models import Article, SourceConfig
from .providers.telegram import TelegramClient
from .sources import load_sources
from .storage.store import Store


def _open_store(database: str | None) -> Store:
    store = Store(database)
    store.migrate()
    return store


def cmd_migrate(args: argparse.Namespace) -> int:
    store = _open_store(args.database)
    store.close()
    print("Миграции применены.")
    return 0


def _fetch_with_retry(client: httpx.Client, source: SourceConfig, attempts: int = 2) -> list[Article]:
    """Скачать ленту с одной повторной попыткой: на раннерах GitHub бывают ReadTimeout."""
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            return fetch_source(client, source)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt + 1 < attempts:
                time.sleep(1.5)
    assert last_exc is not None
    raise last_exc


def cmd_ingest(args: argparse.Namespace) -> int:
    sources = load_sources(args.sources)
    active = [source for source in sources if source.active]
    store = None if args.dry_run else _open_store(args.database)
    if store is not None:
        store.save_source_batch(sources)
    total = 0
    # Ленты качаем параллельно: один медленный источник не задерживает остальные.
    with httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=30.0) as client:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {source.id: pool.submit(_fetch_with_retry, client, source) for source in active}
            for source in active:
                try:
                    articles = futures[source.id].result()
                except Exception as exc:  # noqa: BLE001
                    print(f"{source.id:12s} ошибка: {type(exc).__name__}: {exc}")
                    continue
                total += len(articles)
                print(f"{source.id:12s} {len(articles):4d} статей")
                if store is not None:
                    store.save_articles(articles)
    if store is not None:
        print(f"Всего статей в базе: {store.count_articles()}")
        store.close()
    else:
        print(f"[dry-run] получено статей: {total}")
    return 0


def cmd_poll_once(args: argparse.Namespace) -> int:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        print("Не задан TELEGRAM_BOT_TOKEN", file=sys.stderr)
        return 2
    store = _open_store(args.database)
    owner = f"cli-{os.getpid()}"
    if not store.acquire_lease("telegram_poll", owner, ttl_seconds=max(60.0, args.timeout + 30.0)):
        print("Другой процесс уже опрашивает Telegram.")
        store.close()
        return 1
    try:
        with TelegramClient(token) as telegram:
            telegram.delete_webhook()
            runner = PollingRunner(telegram, store, make_demo_handler(telegram))
            outcome = runner.run_once(poll_timeout=args.timeout)
        print(
            f"fetched={outcome.fetched} processed={outcome.processed} "
            f"skipped_duplicates={outcome.skipped_duplicates} offset={outcome.offset}"
        )
        return 0
    finally:
        store.release_lease("telegram_poll", owner)
        store.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tikholenta", description="Тихолента — спокойные новости с проверкой фактов")
    parser.add_argument("--database", default=None, help="URL базы: file:data/tikholenta.db или libsql://... (по умолчанию TURSO_DATABASE_URL)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_migrate = sub.add_parser("migrate", help="применить схему БД")
    p_migrate.set_defaults(func=cmd_migrate)

    p_ingest = sub.add_parser("ingest", help="загрузить RSS-ленты")
    p_ingest.add_argument("--sources", default=None, help="путь к sources.yaml")
    p_ingest.add_argument("--dry-run", action="store_true", help="только показать, что получено")
    p_ingest.set_defaults(func=cmd_ingest)

    p_poll = sub.add_parser("poll-once", help="один шаг long polling Telegram")
    p_poll.add_argument("--timeout", type=int, default=0, help="таймаут long poll, сек")
    p_poll.set_defaults(func=cmd_poll_once)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
