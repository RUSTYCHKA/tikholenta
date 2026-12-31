"""CLI Тихоленты: миграции, ингест RSS, разовый опрос и постоянный запуск на ПК."""
from __future__ import annotations

import argparse
from datetime import datetime
import os
from pathlib import Path
import signal
import sys

import httpx
from dotenv import load_dotenv

from .bot.daemon import BotDaemon, LeaseBusyError
from .bot.handlers import make_demo_handler
from .bot.polling import PollingRunner
from .ingest.service import ingest_all
from .providers.telegram import TelegramClient, TelegramError
from .sources import load_sources
from .storage.store import Store


def _open_store(database: str | None) -> Store:
    store = Store(database)
    store.migrate()
    return store


def _log(message: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)


def cmd_migrate(args: argparse.Namespace) -> int:
    store = _open_store(args.database)
    store.close()
    print("Миграции применены.")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    store = None if args.dry_run else _open_store(args.database)
    try:
        result = ingest_all(store, sources_path=args.sources)
    finally:
        if store is not None:
            store.close()
    if store is None:
        print(f"[dry-run] получено статей: {result.articles}")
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


def cmd_run(args: argparse.Namespace) -> int:
    """Постоянный запуск на ПК: long polling Telegram + ингест RSS по таймеру."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        print(
            "Не задан TELEGRAM_BOT_TOKEN. Создайте .env в корне проекта "
            "(см. .env.example) или задайте переменную окружения.",
            file=sys.stderr,
        )
        return 2
    database = args.database or os.environ.get("TIKHOLENTA_DATABASE")
    store = _open_store(database)

    def _on_sigterm(signum, frame):  # noqa: ANN001, ARG001
        raise KeyboardInterrupt

    previous_sigterm = None
    try:
        previous_sigterm = signal.signal(signal.SIGTERM, _on_sigterm)
    except (ValueError, OSError, AttributeError):
        pass

    try:
        with TelegramClient(token) as telegram:
            try:
                me = telegram.get_me()
            except TelegramError as exc:
                print(f"Telegram отклонил токен: {exc.code} {exc.description}", file=sys.stderr)
                return 2
            except httpx.HTTPError as exc:
                print(f"Не удалось связаться с Telegram: {type(exc).__name__}: {exc}", file=sys.stderr)
                return 2
            telegram.delete_webhook()
            username = me.get("username") or "?"
            _log(f"Бот @{username} запущен. БД: {store.url}")

            sources = load_sources(args.sources)

            def _ingest() -> None:
                _log("Ингест RSS...")
                result = ingest_all(store, sources=sources, log=_log)
                _log(
                    f"Ингест завершён: {result.articles} статей, "
                    f"источников {result.sources_ok}/{result.sources_total}"
                )

            ingest_fn = None if args.no_ingest else _ingest
            if ingest_fn is not None:
                _log(f"Ингест будет запускаться каждые {args.ingest_every} с.")
            else:
                _log("Ингест отключён (--no-ingest).")
            _log(f"Long polling: timeout={args.poll_timeout} с. Ctrl+C — остановить.")

            daemon = BotDaemon(
                telegram,
                store,
                make_demo_handler(telegram),
                ingest=ingest_fn,
                poll_timeout=args.poll_timeout,
                ingest_every=float(args.ingest_every),
                log=_log,
            )
            try:
                daemon.run()
            except LeaseBusyError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            except TelegramError as exc:
                print(f"Ошибка Telegram: {exc.code} {exc.description}", file=sys.stderr)
                return 2
            except KeyboardInterrupt:
                _log("Остановлено.")
            return 0
    finally:
        store.close()
        if previous_sigterm is not None:
            try:
                signal.signal(signal.SIGTERM, previous_sigterm)
            except (ValueError, OSError):
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tikholenta", description="Тихолента — спокойные новости с проверкой фактов")
    parser.add_argument("--database", default=None, help="URL базы: file:data/tikholenta.db или libsql://... (по умолчанию TIKHOLENTA_DATABASE, затем TURSO_DATABASE_URL, затем file:data/tikholenta.db)")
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

    p_run = sub.add_parser("run", help="запустить бота и ингест в цикле (режим для ПК)")
    p_run.add_argument("--sources", default=None, help="путь к sources.yaml")
    p_run.add_argument(
        "--poll-timeout",
        type=int,
        default=int(os.environ.get("POLL_TIMEOUT", "25")),
        help="таймаут long poll, сек (по умолчанию 25)",
    )
    p_run.add_argument(
        "--ingest-every",
        type=int,
        default=int(os.environ.get("INGEST_EVERY_SECONDS", "900")),
        help="как часто обновлять RSS, сек (по умолчанию 900; 0 — при каждом цикле)",
    )
    p_run.add_argument("--no-ingest", action="store_true", help="не загружать RSS, только Telegram")
    p_run.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    # .env из рабочей папки (PyCharm/терминал), иначе ищем вверх от пакета.
    env_file = Path.cwd() / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)
    else:
        load_dotenv(override=False)
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
