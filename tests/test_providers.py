from datetime import datetime, timezone

import httpx

from tikholenta.providers.gdelt import GdeltClient, GdeltError
from tikholenta.providers.google_news import GoogleNewsProvider

SAMPLE_GOOGLE_NEWS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Google News</title>
<item>
  <title>ЦБ рассматривал повышение ключевой ставки до 16% - Банки.ру</title>
  <link>https://news.google.com/rss/articles/abc</link>
  <pubDate>Wed, 30 Dec 2026 16:05:25 GMT</pubDate>
  <source url="https://www.banki.ru">Банки.ру</source>
</item>
<item>
  <title>Курс доллара снизился - РБК</title>
  <link>https://news.google.com/rss/articles/def</link>
  <pubDate>Thu, 31 Dec 2026 10:00:00 GMT</pubDate>
  <source url="https://www.rbc.ru">РБК</source>
</item>
</channel></rss>
"""


def test_google_news_parses_rss() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "news.google.com"
        assert request.url.params["q"] == "ЦБ ставка"
        assert request.url.params["hl"] == "ru"
        return httpx.Response(200, content=SAMPLE_GOOGLE_NEWS.encode("utf-8"))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = GoogleNewsProvider(client=client)
    items = provider.search("ЦБ ставка", max_items=1)
    assert len(items) == 1
    item = items[0]
    assert item.provider == "google_news"
    assert item.title == "ЦБ рассматривал повышение ключевой ставки до 16%"
    assert item.source == "Банки.ру"
    assert item.domain == "banki.ru"
    assert item.published_at == datetime(2026, 12, 30, 16, 5, 25, tzinfo=timezone.utc)
    client.close()


def test_gdelt_retries_on_429_then_parses() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, text="Please limit requests to one every 5 seconds")
        return httpx.Response(
            200,
            json={
                "articles": [
                    {
                        "url": "https://example.ru/news/1",
                        "title": "Тестовая новость",
                        "domain": "example.ru",
                        "seendate": "20261231T120000Z",
                        "language": "Russian",
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gdelt = GdeltClient(client=client, min_interval=0, max_retries=2, sleep=lambda _: None)
    items = gdelt.search("тест")
    assert calls["n"] == 2
    assert len(items) == 1
    assert items[0].domain == "example.ru"
    assert items[0].published_at == datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
    client.close()


def test_gdelt_raises_after_retries() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="slow down")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gdelt = GdeltClient(client=client, min_interval=0, max_retries=2, sleep=lambda _: None)
    try:
        gdelt.search("тест")
    except GdeltError as exc:
        assert "429" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("ожидалась GdeltError")
    client.close()
