import httpx
import pytest

from tikholenta.bot.daemon import BotDaemon, LeaseBusyError
from tikholenta.bot.handlers import WELCOME_TEXT, make_demo_handler
from tikholenta.fakes import FakeTelegramServer
from tikholenta.providers.telegram import TelegramClient, TelegramError


def test_daemon_polls_processes_and_ingests_by_interval(store_factory) -> None:
    with FakeTelegramServer() as server:
        store = store_factory("daemon.db")
        tg = TelegramClient("TEST", base_url=server.base_url)
        server.push_message("/start", chat_id=5)
        server.push_message("привет", chat_id=5)

        fake_handler = make_demo_handler(tg)
        now = [0.0]

        def handler(update):  # каждый апдейт двигает часы на 100 с
            now[0] += 100.0
            fake_handler(update)

        ingest_points: list[float] = []

        def fake_ingest() -> None:
            ingest_points.append(now[0])

        logs: list[str] = []
        daemon = BotDaemon(
            tg,
            store,
            handler,
            ingest=fake_ingest,
            poll_timeout=0,
            ingest_every=60.0,
            max_cycles=2,
            log=logs.append,
            clock=lambda: now[0],
            sleeper=lambda _: None,
        )
        cycles = daemon.run()
        assert cycles == 2
        # первый ингест на старте (t=0), второй — во втором цикле после сдвига часов
        assert ingest_points == [0.0, 200.0]
        assert store.get_offset() == 3
        assert [m["text"] for m in server.sent_messages] == [WELCOME_TEXT, "Принял. Разбор пересланной новости появится, когда подключим LLM и внешний поиск."]
        assert len(server.sent_messages) == 2
        # аренда освобождена после выхода
        assert store.acquire_lease("telegram_poll", "other", ttl_seconds=60)
        tg.close()


def test_daemon_refuses_when_lease_busy(store_factory) -> None:
    store = store_factory("lease.db")
    assert store.acquire_lease("telegram_poll", "other", ttl_seconds=60)
    daemon = BotDaemon(
        telegram=object(),  # type: ignore[arg-type] — до опроса не дойдёт
        store=store,
        handler=lambda upd: None,
        max_cycles=1,
        log=lambda m: None,
        sleeper=lambda _: None,
    )
    with pytest.raises(LeaseBusyError):
        daemon.run()
    # чужая аренда не тронута
    assert not store.acquire_lease("telegram_poll", "third", ttl_seconds=60)


class FlakyTelegram:
    def __init__(self) -> None:
        self.calls = 0

    def get_updates(self, **kwargs):  # noqa: ANN003, ANN201
        self.calls += 1
        if self.calls == 1:
            raise httpx.ConnectTimeout("network down")
        return []


def test_daemon_survives_network_error_with_backoff(store_factory) -> None:
    store = store_factory("net.db")
    tg = FlakyTelegram()
    delays: list[float] = []
    logs: list[str] = []
    daemon = BotDaemon(
        tg,  # type: ignore[arg-type]
        store,
        lambda upd: None,
        poll_timeout=0,
        max_cycles=2,
        log=logs.append,
        sleeper=delays.append,
    )
    assert daemon.run() == 2
    assert tg.calls == 2
    assert delays == [2.0]
    assert any("Ошибка опроса" in line for line in logs)


class UnauthorizedTelegram:
    def get_updates(self, **kwargs):  # noqa: ANN003, ANN201
        raise TelegramError(401, "Unauthorized", "getUpdates")


def test_daemon_propagates_auth_error_and_releases_lease(store_factory) -> None:
    store = store_factory("auth.db")
    daemon = BotDaemon(
        UnauthorizedTelegram(),  # type: ignore[arg-type]
        store,
        lambda upd: None,
        max_cycles=1,
        log=lambda m: None,
        sleeper=lambda _: None,
    )
    with pytest.raises(TelegramError) as exc_info:
        daemon.run()
    assert exc_info.value.code == 401
    assert store.acquire_lease("telegram_poll", "other", ttl_seconds=60)


class ConflictThenOkTelegram:
    def __init__(self) -> None:
        self.calls = 0

    def get_updates(self, **kwargs):  # noqa: ANN003, ANN201
        self.calls += 1
        if self.calls == 1:
            raise TelegramError(409, "Conflict: terminated by other getUpdates request", "getUpdates")
        return []


def test_daemon_retries_on_409_conflict(store_factory) -> None:
    store = store_factory("conflict.db")
    tg = ConflictThenOkTelegram()
    delays: list[float] = []
    logs: list[str] = []
    daemon = BotDaemon(
        tg,  # type: ignore[arg-type]
        store,
        lambda upd: None,
        max_cycles=2,
        log=logs.append,
        sleeper=delays.append,
    )
    assert daemon.run() == 2
    assert tg.calls == 2
    assert delays == [2.0]
    assert any("409" in line and "второй поллер" in line for line in logs)
