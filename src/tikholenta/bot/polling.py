"""Long polling Telegram с сохранением offset и защитой от дублей."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ..providers.telegram import TelegramClient
from ..storage.store import Store


@dataclass
class PollOutcome:
    fetched: int = 0
    processed: int = 0
    skipped_duplicates: int = 0
    offset: int | None = None


class PollingRunner:
    """Один шаг long polling.

    offset — это update_id, который мы ожидаем следующим (last_update_id + 1).
    Передача offset в getUpdates подтверждает Telegram все апдейты с меньшим id.
    Поэтому offset сохраняется в БД только после успешной обработки апдейта,
    а повторная доставка (at-least-once) отсекается таблицей processed_updates.
    """

    def __init__(
        self,
        telegram: TelegramClient,
        store: Store,
        handler: Callable[[dict[str, Any]], None],
        *,
        allowed_updates: tuple[str, ...] = ("message", "callback_query"),
    ):
        self.telegram = telegram
        self.store = store
        self.handler = handler
        self.allowed_updates = allowed_updates

    def run_once(self, *, poll_timeout: int = 0, limit: int = 100) -> PollOutcome:
        stored_offset = self.store.get_offset()
        updates = self.telegram.get_updates(
            offset=stored_offset,
            timeout=poll_timeout,
            limit=limit,
            allowed_updates=list(self.allowed_updates),
        )
        updates = sorted(updates, key=lambda u: int(u["update_id"]))
        outcome = PollOutcome(fetched=len(updates), offset=stored_offset)

        for update in updates:
            update_id = int(update["update_id"])
            if outcome.offset is not None and update_id < outcome.offset:
                continue
            if self.store.is_update_processed(update_id):
                outcome.skipped_duplicates += 1
                outcome.offset = update_id + 1
                self.store.set_offset(outcome.offset)
                continue
            self.handler(update)
            self.store.mark_update_processed(update_id)
            outcome.processed += 1
            outcome.offset = update_id + 1
            self.store.set_offset(outcome.offset)
        return outcome
