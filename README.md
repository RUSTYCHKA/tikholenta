# Тихолента

**Спокойные персональные новости с обязательной проверкой фактов.**

Тихолента собирает новости из курируемого списка российских источников, склеивает перепечатки в сюжеты, проверяет факты по независимым источникам и внешнему поиску, переписывает новость без желтухи и кликбейта — и отдаёт каждый пользователю в его дайджесте. Не «ещё один AI-новостник», а редакционный слой «не врать и не пугать» + персональная подача.

> Статус: ранний прототип. Ядро (ингест, кластеризация, анти-паника, политика верификации, long polling, хранилище) готово и покрыто тестами. `tick.yml` уже работает в GitHub Actions с Turso и Telegram-ботом (ингест + long polling). Генерация карточек, дайджест и проверка пересланных — следующие этапы.

## Что уже работает

- **RSS-ингест** 7 российских источников (ЦБ, ТАСС, Интерфакс, РБК, Коммерсантъ, РИА, Лента) с уровнями доверия A/B/C.
- **Кластеризация в сюжеты** локальными эмбеддингами (fastembed, CPU, без оплаты) — с защитой от «цепочек» через complete-linkage.
- **Анти-паника**: детерминированная рубрика «желтушности» (кликбейт-лексика, капс, крики, слухи, вопросы-приманки).
- **Политика проверки**: перепечатки не считаются независимыми источниками; официальный первоисточник или ≥2 независимых медиа; сверка чисел; вердикты `supported / contradicted / insufficient`.
- **Внешний бесплатный источник**: Google News RSS search (без ключа) + опциональный GDELT.
- **Telegram long polling**: offset в БД, идемпотентность по `update_id`, защита арендой, фейковый Bot API для тестов.
- **LLM-цепочка** OpenAI-совместимых провайдеров (Groq → OpenRouter → Gemini) с фолбэком при 429/5xx.
- **Хранилище** на `libsql-client`: локальный файл для разработки, Turso по URL+токену для GitHub Actions.
- **44 теста** (`pytest`) и живые проверки гипотез: см. [`experiments/RESULTS.md`](experiments/RESULTS.md).
- **Боевой тик**: GitHub Actions `tick.yml` каждые 5 минут — ингест 7 RSS-лент (параллельно, с ретраем) в Turso (HTTP Hrana, batch-вставки) и один шаг `poll-once --timeout 25`.

## Быстрый старт

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,ml]"

# тесты
.\.venv\Scripts\python.exe -m pytest

# миграции + загрузка RSS в локальную БД
.\.venv\Scripts\python.exe -m tikholenta --database file:data/tikholenta.db migrate
.\.venv\Scripts\python.exe -m tikholenta --database file:data/tikholenta.db ingest

# живая проверка гипотез (RSS, эмбеддинги, Google News, Telegram, LLM-эндпоинты, GDELT)
.\.venv\Scripts\python.exe experiments\run_live_checks.py
```

Long polling с реальным ботом (нужен `TELEGRAM_BOT_TOKEN`):

```powershell
$env:TELEGRAM_BOT_TOKEN = "..."
.\.venv\Scripts\python.exe -m tikholenta --database file:data/tikholenta.db poll-once --timeout 25
```

## Как это должно работать целиком

```
Слой «Редакция» (считается один раз на сюжет):
RSS → нормализация → кластеризация → проверка (свои + внешние источники)
   → анти-паника → каноническая карточка → индекс

Слой «Персонализация» (на пользователя):
профиль → retrieval карточек → ранжирование → дайджест → доставка → фидбек
```

Персонализируется **что** показываем (темы, сущности, исключения) и **как** (глубина, «объясни проще»), но не факты и не уровень тревоги. Анти-паника — общая редакционная политика.

## Структура

```
src/tikholenta/
  models.py           доменные модели (Article, Story, ClaimCheck, …)
  sources.py          реестр источников и tier по домену
  ingest/rss.py       загрузка и разбор RSS
  cluster.py          кластеризация эмбеддингов (single/average/complete)
  panic.py            рубрика анти-паники
  verify.py           независимость источников, числа, вердикты
  providers/          telegram, google_news, gdelt, llm
  bot/                long polling и демо-обработчики
  storage/            schema.sql и Store (libSQL/Turso)
  fakes.py            фейковый Telegram Bot API для тестов
  cli.py              `tikholenta migrate|ingest|poll-once`
config/sources.yaml   курируемый список RSS и уровни доверия
experiments/          живые проверки и отчёт RESULTS.md
tests/                42 теста
```

## Бесплатный стек

| Компонент | Выбор | Примечание |
|---|---|---|
| Хостинг | GitHub Actions (cron `*/5`) | public-репо; long polling без домена и вебхука |
| БД | Turso (free) | локально — `file:data/tikholenta.db` |
| LLM | OpenRouter free / Groq free / Gemini free | ключи в GitHub Secrets, фолбэк по цепочке |
| Эмбеддинги | fastembed `paraphrase-multilingual-MiniLM-L12-v2` | 384 dim, ~0.22 ГБ, CPU |
| Внешний поиск | Google News RSS | без ключа; GDELT — только fallback (нестабилен) |

Подробности и цифры замеров — в [`experiments/RESULTS.md`](experiments/RESULTS.md).

## Переменные окружения

| Переменная | Назначение |
|---|---|
| `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN` | облачная БД (если не заданы — локальный файл) |
| `TELEGRAM_BOT_TOKEN` | бот для `poll-once` |
| `GROQ_API_KEY` / `OPENROUTER_API_KEY` / `GEMINI_API_KEY` | бесплатные LLM (можно несколько) |
| `*_MODEL`, `*_BASE_URL` | переопределение модели/эндпоинта провайдера |
| `TIKHOLENTA_SOURCES` | путь к `sources.yaml` |

## Ограничения и планы

- Кластеризация по эмбеддингам иногда путает события с похожей формулировкой — нужны сущностная проверка/LLM-арбитр; справочные документы ЦБ надо отфильтровывать.
- Проверка утверждений пока использует готовые entailment-метки; загрузка полных текстов доказательств и LLM-судья — следующий шаг.
- Генерация спокойных карточек, дайджест по расписанию, персональный профиль и `tick.yml` с heartbeat — впереди.
- GDELT нестабилен (429/обрывы) — не основной источник.
- Turso работает через HTTP (`libsql://` автоматически переводится в `https://`); WebSocket-режим старого `libsql-client` с Turso несовместим.
- Реальный ответ Telegram-бота на входящее сообщение ещё не проверен: нужен `/start` боту (сетевой доступ и `poll-once` в Actions уже работают).
