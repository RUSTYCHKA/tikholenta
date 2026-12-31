from datetime import datetime, timezone

from tikholenta.models import Article, SourceConfig, SourceTier, Story


def test_migrate_is_idempotent_and_kv_works(store_factory) -> None:
    store = store_factory()
    store.migrate()
    assert store.kv_get("missing") is None
    store.kv_set("hello", "мир")
    assert store.kv_get("hello") == "мир"
    assert store.get_offset() is None
    store.set_offset(42)
    assert store.get_offset() == 42


def test_processed_updates(store_factory) -> None:
    store = store_factory()
    assert not store.is_update_processed(100)
    store.mark_update_processed(100)
    store.mark_update_processed(100)
    assert store.is_update_processed(100)


def test_leases(store_factory) -> None:
    store = store_factory()
    assert store.acquire_lease("tick", "a", ttl_seconds=60)
    assert not store.acquire_lease("tick", "b", ttl_seconds=60)
    assert store.acquire_lease("tick", "a", ttl_seconds=60)  # продление своим же владельцем
    store.release_lease("tick", "a")
    assert store.acquire_lease("tick", "b", ttl_seconds=60)

    assert store.acquire_lease("gone", "c", ttl_seconds=-1)
    assert store.acquire_lease("gone", "d", ttl_seconds=60)


def test_provider_usage(store_factory) -> None:
    store = store_factory()
    store.record_provider_usage("2026-12-31", "groq")
    store.record_provider_usage("2026-12-31", "groq", amount=2)
    assert store.get_provider_usage("2026-12-31", "groq") == 3
    assert store.get_provider_usage("2026-12-31", "gemini") == 0


def test_articles_sources_and_stories(store_factory) -> None:
    store = store_factory()
    source = SourceConfig(id="tass", name="ТАСС", rss="https://tass.ru/rss/v2.xml", domain="tass.ru", tier=SourceTier.B)
    store.save_source(source)
    store.save_source(source)
    article = Article(
        id="a1",
        source_id="tass",
        source_name="ТАСС",
        domain="tass.ru",
        tier=SourceTier.B,
        url="https://tass.ru/news/1",
        title="Новость",
        published_at=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc),
    )
    store.save_article(article)
    store.save_article(article)
    assert store.count_articles() == 1
    story = Story(id="s1", title="Сюжет", article_ids=["a1"])
    store.save_story(story, similarities={"a1": 0.9})
    store.save_story(story)


def test_jobs_queue(store_factory) -> None:
    store = store_factory()
    first = store.enqueue_job("check", {"text": "новость 1"})
    second = store.enqueue_job("check", {"text": "новость 2"})
    store.enqueue_job("other", {"text": "не то"})
    claimed = store.claim_jobs("check", limit=1)
    assert len(claimed) == 1
    assert claimed[0]["id"] == first
    assert claimed[0]["payload"] == {"text": "новость 1"}
    store.finish_job(first)
    remaining = store.claim_jobs("check", limit=5)
    assert [j["id"] for j in remaining] == [second]
    assert second != first


def test_resolve_url_maps_libsql_to_https() -> None:
    from tikholenta.storage.store import _resolve_url

    assert _resolve_url("libsql://db.turso.io") == "https://db.turso.io"
    assert _resolve_url("https://db.turso.io") == "https://db.turso.io"
    assert _resolve_url("file:data/x.db").startswith("file:")


def test_save_articles_in_batch_is_idempotent(store_factory) -> None:
    store = store_factory()
    now = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
    articles = [
        Article(
            id=f"a{i}",
            source_id="tass",
            source_name="ТАСС",
            domain="tass.ru",
            tier=SourceTier.B,
            url=f"https://tass.ru/news/{i}",
            title=f"Новость {i}",
            published_at=now,
        )
        for i in range(250)
    ]
    store.save_articles(articles)
    store.save_articles(articles)
    assert store.count_articles() == 250


def test_nested_directory_is_created(tmp_path) -> None:
    from tikholenta.storage.store import Store

    store = Store(url=f"file:{tmp_path / 'nested' / 'tikholenta.db'}")
    try:
        store.migrate()
        store.kv_set("ok", "1")
        assert store.kv_get("ok") == "1"
    finally:
        store.close()
