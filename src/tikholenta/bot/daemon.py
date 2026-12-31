"""Постоянный long polling на ПК: опрос Telegram + периодический ингест RSS."""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable

from ..providers.telegram import TelegramClient, TelegramError
from ..storage.store import Store
from .polling import PollingRunner

LEASE_NAME = "telegram_poll"


class LeaseBusyError(RuntimeError):
    """Другой процесс уже держит аренду поллера."""


class BotDaemon:
    """Бесконечный (или ограниченный max_cycles) цикл long polling.

    - Каждую итерацию продлевает аренду в БД (защита от второго поллера).
    - Периодически (ingest_every секунд) запускает ингест RSS в том же потоке.
    - Ошибки сети/Telegram логирует и повторяет с экспоненциальной паузой.
    - 401/404 (неверный токен) пробрасывает наружу — повторять бессмысленно.
    - Аренда освобождается в finally, в том числе при Ctrl+C / SIGTERM.
    """

    def __init__(
        self,
        telegram: TelegramClient,
        store: Store,
        handler: Callable[[dict[str, Any]], None],
        *,
        ingest: Callable[[], Any] | None = None,
        poll_timeout: int = 25,
        ingest_every: float = 900.0,
        owner: str | None = None,
        lease_ttl: float | None = None,
        max_cycles: int | None = None,
        stop_event: threading.Event | None = None,
        log: Callable[[str], Any] = print,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ):
        self.telegram = telegram
        self.store = store
        self.handler = handler
        self.ingest = ingest
        self.poll_timeout = poll_timeout
        self.ingest_every = ingest_every
        self.owner = owner or f"pc-{os.getpid()}"
        self.lease_ttl = lease_ttl if lease_ttl is not None else max(120.0, poll_timeout + 90.0)
        self.max_cycles = max_cycles
        self.stop_event = stop_event
        self.log = log
        self.clock = clock
        self.sleeper = sleeper
        self.runner = PollingRunner(telegram, store, handler)

    def _renew_lease(self) -> None:
        if not self.store.acquire_lease(LEASE_NAME, self.owner, ttl_seconds=self.lease_ttl):
            raise LeaseBusyError("Другой процесс уже опрашивает Telegram (аренда занята).")

    def run(self) -> int:
        """Запустить цикл; вернуть количество выполненных циклов."""
        cycles = 0
        last_ingest: float | None = None
        errors_in_row = 0
        try:
            while self.max_cycles is None or cycles < self.max_cycles:
                if self.stop_event is not None and self.stop_event.is_set():
                    break
                self._renew_lease()

                now = self.clock()
                if self.ingest is not None and (
                    last_ingest is None or now - last_ingest >= self.ingest_every
                ):
                    try:
                        self.ingest()
                    except Exception as exc:  # noqa: BLE001
                        self.log(f"Ингест упал: {type(exc).__name__}: {exc}")
                    last_ingest = self.clock()

                try:
                    outcome = self.runner.run_once(poll_timeout=self.poll_timeout)
                except TelegramError as exc:
                    if exc.code in (401, 404):
                        raise
                    errors_in_row += 1
                    delay = min(30.0, float(2 ** min(errors_in_row, 5)))
                    hint = " (вебхук или второй поллер?)" if exc.code == 409 else ""
                    self.log(
                        f"Ошибка Telegram {exc.code}: {exc.description}{hint}; повтор через {delay:.0f} с"
                    )
                    self.sleeper(delay)
                    cycles += 1
                    continue
                except Exception as exc:  # noqa: BLE001 — сеть, таймауты, сбои обработчика
                    errors_in_row += 1
                    delay = min(30.0, float(2 ** min(errors_in_row, 5)))
                    self.log(f"Ошибка опроса: {type(exc).__name__}: {exc}; повтор через {delay:.0f} с")
                    self.sleeper(delay)
                    cycles += 1
                    continue

                errors_in_row = 0
                if outcome.fetched:
                    self.log(
                        f"Апдейты: получено {outcome.fetched}, обработано {outcome.processed}, "
                        f"дублей {outcome.skipped_duplicates}, offset={outcome.offset}"
                    )
                cycles += 1
        finally:
            try:
                self.store.release_lease(LEASE_NAME, self.owner)
            except Exception:  # noqa: BLE001
                pass
        return cycles
