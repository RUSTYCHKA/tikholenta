import threading
import time

import pytest

from tikholenta.bot.handlers import STUB_REPLY, WELCOME_TEXT, make_demo_handler
from tikholenta.bot.polling import PollingRunner
from tikholenta.fakes import FakeTelegramServer
from tikholenta.providers.telegram import TelegramClient, TelegramError


def test_auth_error_and_get_me(store_factory) -> None:
    with FakeTelegramServer("TEST") as server:
        bad = TelegramClient("WRONG", base_url=server.base_url)
        with pytest.raises(TelegramError) as exc_info:
            bad.get_me()
        assert exc_info.value.code == 401
        bad.close()

        tg = TelegramClient("TEST", base_url=server.base_url)
        assert tg.get_me()["username"] == "tikholenta_test_bot"
        assert tg.delete_webhook() is True
        tg.close()


def test_polling_runner_processes_updates_and_confirms_offset(store_factory) -> None:
    with FakeTelegramServer() as server:
        store = store_factory("poll.db")
        tg = TelegramClient("TEST", base_url=server.base_url)
        server.push_message("/start")
        server.push_message("Привет")

        runner = PollingRunner(tg, store, make_demo_handler(tg))
        outcome = runner.run_once()
        assert (outcome.fetched, outcome.processed, outcome.skipped_duplicates) == (2, 2, 0)
        assert outcome.offset == 3
        assert store.get_offset() == 3
        assert [m["text"] for m in server.sent_messages] == [WELCOME_TEXT, STUB_REPLY]
        assert server.sent_messages[0]["chat_id"] == 1
        # offset подтверждается только следующим вызовом getUpdates
        assert server.confirmed_below == 0

        second = runner.run_once()
        assert second.fetched == 0
        assert server.confirmed_below == 3

        server.push_message("Новое сообщение")
        third = runner.run_once()
        assert (third.fetched, third.processed) == (1, 1)
        assert third.offset == 4
        assert len(server.sent_messages) == 3
        tg.close()


def test_duplicate_update_is_skipped_after_crash(store_factory) -> None:
    with FakeTelegramServer() as server:
        store = store_factory("poll.db")
        tg = TelegramClient("TEST", base_url=server.base_url)
        server.push_message("первое", update_id=10)
        server.push_message("второе", update_id=11)
        # имитируем падение после обработки 10-го апдейта, но до сохранения offset
        store.mark_update_processed(10)

        handler_calls: list[int] = []
        runner = PollingRunner(tg, store, lambda upd: handler_calls.append(upd["update_id"]))
        outcome = runner.run_once()
        assert handler_calls == [11]
        assert (outcome.fetched, outcome.processed, outcome.skipped_duplicates) == (2, 1, 1)
        assert store.get_offset() == 12
        tg.close()


def test_long_polling_waits_for_new_update() -> None:
    with FakeTelegramServer() as server:
        tg = TelegramClient("TEST", base_url=server.base_url, timeout=5)
        result: list[list[dict]] = []

        def poll() -> None:
            result.append(tg.get_updates(timeout=2))

        started = time.monotonic()
        thread = threading.Thread(target=poll)
        thread.start()
        time.sleep(0.3)
        server.push_message("пришло во время ожидания")
        thread.join(timeout=3)
        elapsed = time.monotonic() - started

        assert result and len(result[0]) == 1
        assert result[0][0]["message"]["text"] == "пришло во время ожидания"
        assert elapsed < 1.5
        method, params = server.api_calls[-1]
        assert method == "getUpdates" and params["timeout"] == 2
        tg.close()


def test_get_updates_passes_allowed_updates(store_factory) -> None:
    with FakeTelegramServer() as server:
        store = store_factory("poll.db")
        tg = TelegramClient("TEST", base_url=server.base_url)
        runner = PollingRunner(tg, store, lambda upd: None)
        runner.run_once()
        method, params = server.api_calls[-1]
        assert method == "getUpdates"
        assert params["allowed_updates"] == ["message", "callback_query"]
        tg.close()
