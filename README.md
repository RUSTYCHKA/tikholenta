# Тихолента

**Спокойные персональные новости с обязательной проверкой фактов.**

Тихолента собирает новости из курируемого списка российских источников, склеивает перепечатки в сюжеты, проверяет факты по независимым источникам и внешнему поиску, переписывает новость без желтухи и кликбейта — и отдаёт каждый пользователю в его дайджесте. Не «ещё один AI-новостник», а редакционный слой «не врать и не пугать» + персональная подача.

> Статус: ранний прототип. Ядро (ингест, кластеризация, анти-паника, политика верификации, long polling, хранилище) готово и покрыто тестами. Бот запускается **с ПК** (PyCharm или Docker): постоянный long polling Telegram + ингест RSS по таймеру. Генерация карточек, дайджест и проверка пересланных — следующие этапы.

## Что уже работает

- **RSS-ингест** 7 российских источников (ЦБ, ТАСС, Интерфакс, РБК, Коммерсантъ, РИА, Лента) с уровнями доверия A/B/C. Ленты качаются параллельно, с одним повтором на таймаут, статьи пишутся в БД batch-вставками.
- **Постоянный запуск на ПК**: `tikholenta run` — long polling Telegram (`getUpdates`, timeout 25 с) + ингест RSS каждые 15 минут в одном процессе; offset и обработанные `update_id` хранятся в БД, аренда защищает от второго поллера, при обрывах — ретраи с паузой, при Ctrl+C / SIGTERM аренда освобождается.
- **Кластеризация в сюжеты** локальными эмбеддингами (fastembed, CPU, без оплаты) — с защитой от «цепочек» через complete-linkage.
- **Анти-паника**: детерминированная рубрика «желтушности» (кликбейт-лексика, капс, крики, слухи, вопросы-приманки).
- **Политика проверки**: перепечатки не считаются независимыми источниками; официальный первоисточник или ≥2 независимых медиа; сверка чисел; вердикты `supported / contradicted / insufficient`.
- **Внешний бесплатный источник**: Google News RSS search (без ключа) + опциональный GDELT.
- **LLM-цепочка** OpenAI-совместимых провайдеров (Groq → OpenRouter → Gemini) с фолбэком при 429/5xx.
- **Хранилище** на `libsql-client`: по умолчанию локальный файл `data/tikholenta.db`; Turso — опционально (через `TURSO_DATABASE_URL` / `TURSO_AUTH_TOKEN`, работает по HTTP).
- **49 тестов** (`pytest`) и живые проверки гипотез: см. [`experiments/RESULTS.md`](experiments/RESULTS.md).

## Быстрый старт в PyCharm

1. Откройте папку проекта в PyCharm и выберите интерпретатор `.venv` (Python 3.14). Если venv ещё нет:
   ```powershell
   py -3.14 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e ".[dev,ml]"
   ```
2. Скопируйте `.env.example` в `.env` и впишите токен бота от @BotFather:
   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```
   Файл `.env` в git не попадает. Для текущего этапа достаточно `TELEGRAM_BOT_TOKEN`.
3. В PyCharm в списке конфигураций запуска выберите **«Тихолента (локально)»** (лежит в `.run/Tikholenta.run.xml`) и нажмите **Run**.
   Если конфигурация не подхватилась: *Run → Edit Configurations → + → Python* → Script: `main.py`, Working directory: корень проекта, Environment file: `.env` (или переменная `PYTHONUNBUFFERED=1`).
4. В консоли появится `Бот @... запущен`, затем ингест RSS, затем бот отвечает на сообщения в Telegram.
   Остановить — кнопкой Stop (или Ctrl+C в терминале).

`main.py` — просто обёртка, запускающая `tikholenta run`; из терминала то же самое:

```powershell
.\.venv\Scripts\python.exe main.py
# или
.\.venv\Scripts\python.exe -m tikholenta run
```

## Запуск через Docker

Docker подойдёт, если не хочется держать открытой PyCharm:

```powershell
Copy-Item .env.example .env   # один раз заполнить TELEGRAM_BOT_TOKEN
docker compose up --build -d
docker compose logs -f bot    # смотреть логи
docker compose down           # остановить
```

- База лежит в `./data/tikholenta.db` (volume `./data:/app/data`) и переживает перезапуск контейнера.
- `restart: unless-stopped` — контейнер поднимается после перезагрузки Docker.
- `.env` не копируется в образ (см. `.dockerignore`), передаётся в контейнер через `env_file`.
- Docker-образ также можно запустить из PyCharm Professional: правый клик по `docker-compose.yml` → Run.

## CLI

```powershell
# основной режим: бот + ингест RSS по таймеру
.\.venv\Scripts\python.exe -m tikholenta run
.\.venv\Scripts\python.exe -m tikholenta run --poll-timeout 25 --ingest-every 900
.\.venv\Scripts\python.exe -m tikholenta run --no-ingest          # только Telegram
.\.venv\Scripts\python.exe -m tikholenta run --ingest-every 0     # ингест на каждом цикле

# разовые команды
.\.venv\Scripts\python.exe -m tikholenta migrate
.\.venv\Scripts\python.exe -m tikholenta ingest [--dry-run]
.\.venv\Scripts\python.exe -m tikholenta poll-once --timeout 25
```

Глобальный флаг `--database` (до подкоманды) задаёт БД: `file:data/tikholenta.db`, `file:/абсолютный/путь` или `libsql://...`.

## Как устроен запуск на ПК

```
[ПК / PyCharm]  или  [Docker-контейнер]
   │
   ├─ раз в ingest_every секунд: ingest_all()
   │     RSS 7 источников (параллельно, ретрай) → batch-вставка в локальную БД
   │
   └─ постоянно: BotDaemon
         getUpdates(timeout=25) → проверка update_id (дедупликация)
         → handler (сейчас демо-ответы /start, /help, прочее)
         → sendMessage → offset сохраняется в БД только после успешной обработки
         ошибки сети/Telegram → пауза с backoff; 401 — остановка
         аренда в БД продлевается каждый цикл, освобождается в finally
```

Два процесса с одним токеном Telegram одновременно работать не могут (Telegram вернёт `409 Conflict`), поэтому cron в GitHub Actions удалён: бот живёт локально (или в локальном Docker). Если позже захочется вернуться в облако — код `Store` и `BotDaemon` к этому готовы.

Turso для локального запуска **не нужен**: по умолчанию используется `data/tikholenta.db`. Если задать `TURSO_DATABASE_URL` и `TURSO_AUTH_TOKEN`, та же схема будет работать в облаке (проверено, см. `experiments/RESULTS.md`).

## Структура

```
main.py               запуск «в один клик» для PyCharm (вызывает tikholenta run)
Dockerfile            образ для запуска на ПК в Docker
docker-compose.yml    бот + volume для data/
.env.example          шаблон переменных окружения
.run/Tikholenta.run.xml  готовая PyCharm-конфигурация

src/tikholenta/
  models.py           доменные модели (Article, Story, ClaimEvidence, …)
  sources.py          реестр источников и tier по домену
  ingest/rss.py       загрузка и разбор RSS
  ingest/service.py   параллельный ингест, ретраи, сохранение
  cluster.py          кластеризация эмбеддингов (single/average/complete)
  panic.py            рубрика анти-паники
  verify.py           независимость источников, числа, вердикты
  providers/          telegram, google_news, gdelt, llm
  bot/daemon.py       постоянный цикл: long polling + ингест по таймеру
  bot/polling.py      один шаг polling, offset и дедупликация
  bot/handlers.py     демо-обработчики сообщений
  storage/            schema.sql и Store (локальный libSQL / Turso HTTP)
  fakes.py            фейковый Telegram Bot API для тестов
  cli.py              migrate | ingest | poll-once | run
config/sources.yaml   курируемый список RSS и уровни доверия
experiments/          живые проверки и отчёт RESULTS.md
tests/                49 тестов
```

## Переменные окружения

| Переменная | Назначение |
|---|---|
| `TELEGRAM_BOT_TOKEN` | **обязательно**: токен бота от @BotFather |
| `TIKHOLENTA_DATABASE` | путь к БД (по умолчанию `file:data/tikholenta.db`; в Docker — `file:/app/data/tikholenta.db`) |
| `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN` | опционально: облачная БД Turso вместо локального файла |
| `INGEST_EVERY_SECONDS` | интервал ингеста RSS, сек (по умолчанию 900) |
| `POLL_TIMEOUT` | таймаут long polling, сек (по умолчанию 25) |
| `GROQ_API_KEY` / `OPENROUTER_API_KEY` / `GEMINI_API_KEY` | бесплатные LLM (понадобятся на следующих этапах; можно несколько) |
| `*_MODEL`, `*_BASE_URL` | переопределение модели/эндпоинта провайдера LLM |

## Ограничения и планы

- В `run` пока встроен только ингест + демо-ответы бота; кластеризация, проверка и карточки выполняются отдельными модулями/экспериментами и будут подключены к пайплайну дайджеста.
- Кластеризация по эмбеддингам иногда путает события с похожей формулировкой — нужны сущностная проверка/LLM-арбитр; справочные документы ЦБ надо отфильтровывать.
- Проверка утверждений пока использует готовые entailment-метки; загрузка полных текстов доказательств и LLM-судья — следующий шаг.
- Генерация спокойных карточек, дайджест по расписанию, персональный профиль и «проверь пересланное» — впереди.
- GDELT нестабилен (429/обрывы) — не основной источник.
- Turso работает через HTTP (`libsql://` автоматически переводится в `https://`); WebSocket-режим старого `libsql-client` с Turso несовместим.
