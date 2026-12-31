"""Живые проверки гипотез Тихоленты (реальные RSS, Google News, Telegram, модели).

Запуск:
    .venv\\Scripts\\python.exe experiments\\run_live_checks.py

Пишет experiments/results.json и печатает сводку в консоль.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import httpx  # noqa: E402
import numpy as np  # noqa: E402

from tikholenta.bot.handlers import make_demo_handler  # noqa: E402
from tikholenta.bot.polling import PollingRunner  # noqa: E402
from tikholenta.cluster import cluster_embeddings  # noqa: E402
from tikholenta.fakes import FakeTelegramServer  # noqa: E402
from tikholenta.ingest.rss import USER_AGENT, article_text, fetch_source  # noqa: E402
from tikholenta.providers.gdelt import GdeltClient, GdeltError  # noqa: E402
from tikholenta.providers.google_news import GoogleNewsProvider  # noqa: E402
from tikholenta.providers.telegram import TelegramClient, TelegramError  # noqa: E402
from tikholenta.sources import load_sources  # noqa: E402
from tikholenta.storage.store import Store  # noqa: E402

RESULTS_PATH = ROOT / "experiments" / "results.json"
EMBED_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
THRESHOLDS = [0.65, 0.70, 0.75, 0.80]
LINKAGE = "complete"
SELECTED_THRESHOLD = "0.75"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------- RSS
def check_rss(client: httpx.Client) -> tuple[list, dict]:
    sources = load_sources(ROOT / "config" / "sources.yaml")
    articles = []
    per_source = []
    t_all = time.perf_counter()
    for source in sources:
        t0 = time.perf_counter()
        try:
            items = fetch_source(client, source)
            elapsed = time.perf_counter() - t0
            articles.extend(items)
            per_source.append(
                {
                    "id": source.id,
                    "tier": source.tier.value,
                    "status": "ok",
                    "count": len(items),
                    "seconds": round(elapsed, 2),
                    "sample": items[0].title[:80] if items else "",
                }
            )
        except Exception as exc:  # noqa: BLE001
            per_source.append(
                {
                    "id": source.id,
                    "tier": source.tier.value,
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                    "seconds": round(time.perf_counter() - t0, 2),
                }
            )
    summary = {
        "sources_ok": sum(1 for s in per_source if s["status"] == "ok"),
        "sources_total": len(sources),
        "articles_total": len(articles),
        "seconds_total": round(time.perf_counter() - t_all, 2),
        "per_source": per_source,
    }
    return articles, summary


# -------------------------------------------------------------- embeddings
def check_embeddings(articles: list) -> tuple[np.ndarray, dict]:
    from fastembed import TextEmbedding

    t0 = time.perf_counter()
    model = TextEmbedding(model_name=EMBED_MODEL)
    load_seconds = time.perf_counter() - t0
    texts = [article_text(a) for a in articles]
    t1 = time.perf_counter()
    vectors = np.array(list(model.embed(texts)), dtype=np.float32)
    embed_seconds = time.perf_counter() - t1
    info = {
        "model": EMBED_MODEL,
        "dim": int(vectors.shape[1]),
        "texts": len(texts),
        "load_seconds": round(load_seconds, 2),
        "embed_seconds": round(embed_seconds, 2),
        "texts_per_second": int(len(texts) / embed_seconds) if embed_seconds else None,
    }
    return vectors, info


# --------------------------------------------------------------- clustering
def describe_clusters(articles: list, clusters: list[list[int]], *, max_examples: int = 4) -> dict:
    multi = []
    for members in clusters:
        source_ids = {articles[i].source_id for i in members}
        if len(source_ids) >= 2:
            multi.append((len(source_ids), len(members), members))
    multi.sort(key=lambda x: (-x[0], -x[1]))
    examples = []
    for source_count, member_count, members in multi[:max_examples]:
        examples.append(
            {
                "sources": sorted({articles[i].source_id for i in members}),
                "titles": [f"[{articles[i].source_id}] {articles[i].title[:95]}" for i in members[:6]],
            }
        )
    sizes = sorted((len(c) for c in clusters), reverse=True)
    return {
        "clusters": len(clusters),
        "multi_source_clusters": len(multi),
        "largest_cluster": sizes[0] if sizes else 0,
        "examples": examples,
    }


def check_clustering(articles: list, vectors: np.ndarray) -> dict:
    timestamps = [a.published_at.timestamp() if a.published_at else None for a in articles]
    sweep = {}
    selected = None
    for threshold in THRESHOLDS:
        t0 = time.perf_counter()
        clusters = cluster_embeddings(
            vectors, threshold=threshold, linkage=LINKAGE, timestamps=timestamps, max_gap_hours=48
        )
        elapsed = time.perf_counter() - t0
        summary = describe_clusters(articles, clusters)
        summary["seconds"] = round(elapsed, 2)
        sweep[f"{threshold:.2f}"] = summary
        if f"{threshold:.2f}" == SELECTED_THRESHOLD:
            selected = summary
    return {
        "linkage": LINKAGE,
        "thresholds": sweep,
        "selected_threshold": SELECTED_THRESHOLD,
        "selected": selected,
    }


# ------------------------------------------------------------- Google News
def check_google_news(client: httpx.Client) -> dict:
    provider = GoogleNewsProvider(client=client)
    queries = ["ЦБ ключевая ставка", "курс доллара"]
    out = {}
    for query in queries:
        t0 = time.perf_counter()
        try:
            items = provider.search(query, max_items=100)
            elapsed = time.perf_counter() - t0
            domains = sorted({i.domain for i in items})
            out[query] = {
                "status": "ok",
                "seconds": round(elapsed, 2),
                "items": len(items),
                "distinct_domains": len(domains),
                "sample_domains": domains[:8],
                "sample_items": [
                    {
                        "title": i.title[:90],
                        "source": i.source,
                        "domain": i.domain,
                        "published_at": i.published_at.isoformat() if i.published_at else None,
                    }
                    for i in items[:3]
                ],
            }
        except Exception as exc:  # noqa: BLE001
            out[query] = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
    return out


# ------------------------------------------------------------------- GDELT
def check_gdelt() -> dict:
    gdelt = GdeltClient(min_interval=6.0, max_retries=2, timeout=25.0)
    t0 = time.perf_counter()
    try:
        items = gdelt.search('"ключевая ставка"', max_records=10, timespan="3d")
        return {
            "status": "ok",
            "seconds": round(time.perf_counter() - t0, 2),
            "items": len(items),
            "sample": [i.title[:80] for i in items[:3]],
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "seconds": round(time.perf_counter() - t0, 2), "error": str(exc)[:300]}
    finally:
        gdelt.close()


# ---------------------------------------------------------------- Telegram
def check_telegram_live() -> dict:
    result: dict = {}
    t0 = time.perf_counter()
    bad = TelegramClient("123456:TEST_TOKEN", timeout=15.0)
    try:
        bad.get_me()
        result["real_api_bad_token"] = {"reachable": True, "unexpected": "getMe succeeded with fake token"}
    except TelegramError as exc:
        result["real_api_bad_token"] = {
            "reachable": True,
            "code": exc.code,
            "description": exc.description,
            "seconds": round(time.perf_counter() - t0, 2),
        }
    except Exception as exc:  # noqa: BLE001
        result["real_api_bad_token"] = {"reachable": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        bad.close()

    with tempfile.TemporaryDirectory() as tmp, FakeTelegramServer("TEST") as server:
        store = Store(url=f"file:{Path(tmp) / 'poll.db'}")
        store.migrate()
        tg = TelegramClient("TEST", base_url=server.base_url)
        try:
            server.push_message("/start", chat_id=7)
            server.push_message("Проверь: ЦБ повысил ставку до 16%", chat_id=7)
            runner = PollingRunner(tg, store, make_demo_handler(tg))
            first = runner.run_once()
            second = runner.run_once()
            result["fake_long_polling"] = {
                "first_run": first.__dict__,
                "second_run": second.__dict__,
                "stored_offset": store.get_offset(),
                "confirmed_below": server.confirmed_below,
                "sent_messages": [
                    {"chat_id": m.get("chat_id"), "text": m.get("text", "")[:70]} for m in server.sent_messages
                ],
                "api_methods": [m for m, _ in server.api_calls],
            }
        finally:
            tg.close()
            store.close()
    return result


# -------------------------------------------------------------------- LLM
def check_llm_endpoints(client: httpx.Client) -> dict:
    endpoints = {
        "openrouter_models": "https://openrouter.ai/api/v1/models",
        "groq_models": "https://api.groq.com/openai/v1/models",
        "gemini_models": "https://generativelanguage.googleapis.com/v1beta/models",
    }
    out: dict = {"inference_tested": False, "note": "нет API-ключей: проверяем только доступность эндпоинтов"}
    for name, url in endpoints.items():
        t0 = time.perf_counter()
        try:
            r = client.get(url, timeout=20.0)
            entry: dict = {"http": r.status_code, "seconds": round(time.perf_counter() - t0, 2)}
            if name == "openrouter_models" and r.status_code == 200:
                data = r.json().get("data", [])
                free = [
                    m for m in data
                    if str(m.get("pricing", {}).get("prompt")) in {"0", "0.0"}
                    and str(m.get("pricing", {}).get("completion")) in {"0", "0.0"}
                ]
                free_text = [
                    m for m in free
                    if str((m.get("architecture") or {}).get("modality", "")).endswith("->text")
                ]
                entry["models_total"] = len(data)
                entry["free_models"] = len(free)
                entry["free_text_output_models"] = len(free_text)
                entry["free_sample"] = [m.get("id") for m in free_text[:6]]
            out[name] = entry
        except Exception as exc:  # noqa: BLE001
            out[name] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


# ----------------------------------------------------------------- storage
def check_storage(articles: list) -> dict:
    out: dict = {"turso_cloud_credentials_present": bool(os.environ.get("TURSO_DATABASE_URL"))}
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(url=f"file:{Path(tmp) / 'nested' / 'tikholenta.db'}")
        try:
            t0 = time.perf_counter()
            store.migrate()
            migrate_seconds = time.perf_counter() - t0
            t1 = time.perf_counter()
            for article in articles[:100]:
                store.save_article(article)
            save_seconds = time.perf_counter() - t1
            store.kv_set("probe", "ok")
            store.acquire_lease("probe", "owner", ttl_seconds=60)
            out["local_libsql_file"] = {
                "ok": True,
                "migrate_seconds": round(migrate_seconds, 2),
                "save_100_articles_seconds": round(save_seconds, 2),
                "articles_in_db": store.count_articles(),
                "kv": store.kv_get("probe"),
            }
        except Exception as exc:  # noqa: BLE001
            out["local_libsql_file"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            store.close()
    return out


def main() -> None:
    started = now_iso()
    results: dict = {"generated_at": started, "python": sys.version.split()[0]}
    client = httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=30.0)
    try:
        print("[1/7] RSS-источники...")
        articles, rss_summary = check_rss(client)
        results["rss"] = rss_summary
        print(f"      получено статей: {len(articles)} из {rss_summary['sources_ok']}/{rss_summary['sources_total']} источников")

        vectors = None
        if articles:
            print("[2/7] Локальные эмбеддинги...")
            vectors, emb_info = check_embeddings(articles)
            results["embeddings"] = emb_info
            print(f"      {emb_info['model']}: {emb_info['texts_per_second']} текстов/с, {emb_info['embed_seconds']} с")
            print("[3/7] Кластеризация по порогам...")
            results["clustering"] = check_clustering(articles, vectors)

        print("[4/7] Google News RSS search (внешний источник)...")
        results["google_news"] = check_google_news(client)

        print("[5/7] Telegram: реальный API без токена + фейковый сервер...")
        results["telegram"] = check_telegram_live()

        print("[6/7] LLM-эндпоинты (без ключей)...")
        results["llm"] = check_llm_endpoints(client)

        print("[7/7] Хранилище libSQL (локальный файл)...")
        results["storage"] = check_storage(articles)

        print("GDELT (может занять ~30–60 с из-за 429/таймаутов)...")
        results["gdelt"] = check_gdelt()

        results["finished_at"] = now_iso()
        RESULTS_PATH.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nРезультаты сохранены в {RESULTS_PATH}")
        print_summary(results)
    finally:
        client.close()


def print_summary(r: dict) -> None:
    print("\n=== СВОДКА ===")
    print("RSS:", r.get("rss", {}).get("articles_total"), "статей;", round(r.get("rss", {}).get("seconds_total", 0), 2), "с")
    for item in r.get("rss", {}).get("per_source", []):
        print(f"  {item['id']:11s} [{item['tier']}] {item.get('status')} count={item.get('count')} {item.get('seconds')}с")
    emb = r.get("embeddings")
    if emb:
        print("Эмбеддинги:", emb["model"], "| dim", emb["dim"], "|", emb["texts_per_second"], "текстов/с")
    cl = r.get("clustering")
    if cl:
        print("Кластеризация:", cl["linkage"], "linkage")
        for th, data in cl["thresholds"].items():
            print(f"  порог {th}: кластеров={data['clusters']}, мульти-источников={data['multi_source_clusters']}, max={data['largest_cluster']}, {data['seconds']}с")
    gn = r.get("google_news", {})
    for q, data in gn.items():
        print(f"Google News [{q}]: status={data.get('status')} items={data.get('items')} domains={data.get('distinct_domains')} {data.get('seconds')}с")
    tg = r.get("telegram", {})
    print("Telegram real API:", tg.get("real_api_bad_token"))
    print("Telegram fake polling:", tg.get("fake_long_polling", {}).get("first_run"))
    llm = r.get("llm", {})
    print("LLM:", {k: v for k, v in llm.items() if k not in {"note"}})
    print("Storage:", r.get("storage"))
    print("GDELT:", r.get("gdelt"))
    ex = cl["selected"]["examples"] if cl else []
    if ex:
        print(f"\nПримеры мульти-источниковых кластеров (порог {cl['selected_threshold']}):")
        for e in ex:
            print("  •", ", ".join(e["sources"]))
            for t in e["titles"][:4]:
                print("     -", t)


if __name__ == "__main__":
    main()
