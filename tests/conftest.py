import pytest

from tikholenta.storage.store import Store


@pytest.fixture
def store_factory(tmp_path):
    """Создаёт Store на временном файле и гарантированно закрывает после теста.

    libsql_client держит фоновый поток, поэтому закрытие обязательно даже при
    падении ассерта — иначе pytest не завершится.
    """
    stores: list[Store] = []

    def _make(name: str = "test.db") -> Store:
        store = Store(url=f"file:{tmp_path / name}")
        store.migrate()
        stores.append(store)
        return store

    yield _make
    for store in stores:
        try:
            store.close()
        except Exception:  # noqa: BLE001
            pass
