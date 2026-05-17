# Brand Radar

Платформа мониторинга и аналитики упоминаний бренда в реальном времени. Система собирает публикации из Telegram-каналов, RSS и веб-источников, анализирует тональность и релевантность с помощью ML, выявляет аномалии и предоставляет бизнес-метрики через веб-интерфейс.

---

## Содержание

- [Архитектура системы](#архитектура-системы)
- [Backend](#backend)
  - [Технологический стек](#технологический-стек-backend)
  - [Структура проекта](#структура-проекта-backend)
  - [Быстрый старт (Docker)](#быстрый-старт-docker)
  - [Локальная разработка](#локальная-разработка)
  - [Переменные окружения](#переменные-окружения-backend)
  - [Модель данных](#модель-данных)
  - [Переходы состояний](#переходы-состояний)
  - [Основной сценарий работы](#основной-сценарий-работы)
  - [API](#api)
  - [Тестирование (backend)](#тестирование-backend)
  - [CI/CD](#cicd)
  - [Миграции базы данных](#миграции-базы-данных)
  - [Ограничения и планы](#ограничения-и-планы)
- [Frontend](#frontend)
  - [Технологический стек](#технологический-стек-frontend)
  - [Структура проекта](#структура-проекта-frontend)
  - [Переменные окружения](#переменные-окружения-frontend)
  - [Запуск](#запуск-frontend)
  - [Тестирование (frontend)](#тестирование-frontend)
  - [Архитектурные решения frontend](#архитектурные-решения-frontend)
- [ML-сервис](#ml-сервис)
  - [Технологический стек](#технологический-стек-ml)
  - [Модели](#модели)
  - [API ML-сервиса](#api-ml-сервиса)
  - [Обучение моделей](#обучение-моделей)
  - [Фидбек и онлайн-переобучение](#фидбек-и-онлайн-переобучение)
  - [Структура проекта](#структура-проекта-ml)
  - [Запуск ML-сервиса](#запуск-ml-сервиса)

---

## Архитектура системы

```
┌─────────────────────────────────────────────────────────────┐
│                        Brand Radar                          │
│                                                             │
│  ┌──────────────┐    ┌──────────────┐    ┌───────────────┐ │
│  │   Frontend   │    │   Backend    │    │  ML-сервис    │ │
│  │  Next.js 15  │◄──►│  FastAPI     │◄──►│  FastAPI      │ │
│  │  React 19    │    │  PostgreSQL  │    │  TF-IDF/BERT  │ │
│  │  port: 80    │    │  Redis       │    │  port: 8001   │ │
│  └──────────────┘    │  port: 8000  │    └───────────────┘ │
│                      └──────────────┘                       │
│                             │                               │
│              ┌──────────────┴──────────────┐               │
│              │       collector_worker       │               │
│              │    (планировщик сбора)       │               │
│              └─────────────────────────────┘               │
└─────────────────────────────────────────────────────────────┘
```

**Потоки данных:**

1. `collector_worker` каждую минуту опрашивает источники (Telegram, RSS, Web)
2. Упоминания дедуплицируются и сохраняются в PostgreSQL
3. Backend отправляет тексты в ML-сервис → получает релевантность + тональность
4. Кластеризация похожих упоминаний через pgvector
5. Проверка spike-порогов → создание алертов
6. Frontend отображает ленту, аналитику и алерты через REST API

**Backend** разбит на два контейнера:

| Контейнер | Назначение |
|---|---|
| `fastapi_app` | HTTP API сервер (FastAPI + Gunicorn + Uvicorn workers) |
| `collector_worker` | Планировщик сбора данных (изолирован от API event loop) |

Подробное описание архитектурных решений — в [ARCHITECTURE.md](ARCHITECTURE.md).

---

# Backend

## Технологический стек (Backend)

| Компонент | Технология |
|---|---|
| Web-фреймворк | FastAPI 0.135 |
| ASGI-сервер | Gunicorn + Uvicorn workers |
| ORM | SQLAlchemy 2.0 (async) |
| БД-драйвер | asyncpg |
| База данных | PostgreSQL 16 + pgvector |
| Кэш | Redis 7 (аналитика, graceful degradation) |
| Миграции | Alembic |
| Валидация | Pydantic v2 |
| Аутентификация | JWT (PyJWT) |
| HTTP-клиент | HTTPX (async) |
| Telegram-коллектор | Telethon (MTProto) |
| RSS/Web-парсинг | BeautifulSoup4 |
| Векторные эмбеддинги | pgvector (хранение в PostgreSQL) |
| Reverse proxy | Nginx |
| Python | 3.12 |

---

## Структура проекта (Backend)

```
backend/
├── app/
│   └── main.py              # Точка входа FastAPI-приложения, lifespan, middleware
├── core/
│   ├── database.py          # Настройка пула соединений SQLAlchemy
│   ├── dependencies.py      # FastAPI DI (сессии, репозитории, аутентификация)
│   └── exceptions.py        # Глобальные обработчики исключений
├── infrastructure/
│   └── cache.py             # Redis-кэш с graceful degradation
├── models/                  # SQLAlchemy-модели (схема БД)
├── repositories/            # Слой доступа к данным (CRUD + сложные запросы)
├── services/                # Бизнес-логика
│   ├── pipeline.py          # Основной ML-пайплайн обработки упоминаний
│   ├── scheduler.py         # Планировщик сбора данных
│   ├── alert.py             # Алертинговая система
│   ├── spike_checker.py     # Детектор аномалий (spikes)
│   └── collector/           # Коллекторы источников (Telegram, RSS, Web)
├── routers/                 # HTTP-маршруты
├── schemas/                 # Pydantic-схемы запросов/ответов
├── worker/
│   └── main.py              # Точка входа воркера-планировщика
├── alembic/                 # Миграции базы данных
├── nginx/                   # Конфигурация Nginx
├── certbot/                 # Let's Encrypt ACME challenge
├── tests/                   # Unit-тесты
├── scripts/
│   ├── start.sh             # Запуск API (миграции → gunicorn)
│   ├── start_worker.sh      # Запуск воркера
│   ├── check_env.sh         # Проверка обязательных переменных среды
│   └── reprocess_ml.py      # Ручная переобработка упоминаний через ML
├── Dockerfile               # Multi-stage образ (builder + runtime)
├── docker-compose.yml       # Оркестрация: app + worker + postgres + redis + nginx
└── ARCHITECTURE.md          # Документация архитектурных решений
```

Слои зависимостей идут строго сверху вниз:

```
routers/        ← HTTP-слой (FastAPI routes, валидация запросов/ответов)
services/       ← Бизнес-логика (оркестрация, переходы состояний)
repositories/   ← Слой доступа к данным (SQLAlchemy async ORM)
models/         ← Доменные модели (SQLAlchemy DeclarativeBase)
schemas/        ← Pydantic-контракты для I/O
core/           ← Инфраструктура (БД, DI, обработка ошибок)
infrastructure/ ← Внешние сервисы (Redis-кэш)
```

---

## Быстрый старт (Docker)

### Предварительные требования

- Docker ≥ 24.0
- Docker Compose ≥ 2.20

### 1. Создать файл `.env`

```bash
cp .env.example .env
# Заполните переменные (см. раздел «Переменные окружения»)
```

### 2. Запустить все сервисы

```bash
docker compose up -d
```

Порядок запуска управляется healthcheck-зависимостями:
1. `postgres` — ждёт готовности pg_isready
2. `redis` — ждёт успешного PING
3. `app` — ждёт healthy postgres и redis, выполняет миграции и seed
4. `worker` — ждёт healthy app и postgres (гарантирует завершение миграций)
5. `nginx` — ждёт healthy app

### 3. Проверить статус

```bash
# Health check API
curl http://localhost:8000/ping

# Интерактивная документация API
open http://localhost:8000/docs
```

---

## Локальная разработка

### Требования

- Python 3.12
- PostgreSQL 16 с расширением pgvector
- Redis 7 (опционально — аналитика работает без кэша)
- ML-сервис на `http://localhost:8001` (опционально — упоминания сохраняются без меток)

### Установка зависимостей

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Настройка переменных окружения

```bash
export SECRET_KEY="your-local-dev-secret-key"
export DB_URL="postgresql+asyncpg://user:password@localhost:5432/mydb"
export ML_API_URL="http://localhost:8001"
# Redis опционален: при его отсутствии аналитика работает без кэша
export REDIS_URL="redis://localhost:6379/0"
```

### Применить миграции

```bash
alembic upgrade head
```

### Запустить API-сервер

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### Запустить воркер (в отдельном терминале)

```bash
python -m worker.main
```

---

## Переменные окружения (Backend)

### Обязательные (production)

| Переменная | Описание |
|---|---|
| `SECRET_KEY` | JWT-ключ для подписи access-токенов |
| `DB_PASSWORD` | Пароль к PostgreSQL |
| `DB_USER` | Имя пользователя PostgreSQL |
| `DB_NAME` | Имя базы данных PostgreSQL |
| `ML_API_URL` | URL ML-сервиса (инференс тональности/релевантности) |
| `TELEGRAM_API_ID` | Числовой ID приложения Telegram (my.telegram.org) |
| `TELEGRAM_API_HASH` | Хэш приложения Telegram |
| `TELEGRAM_BOT_TOKEN` | Токен Telegram-бота |

### Опциональные

| Переменная | По умолчанию | Описание |
|---|---|---|
| `DB_HOST` | `postgres` | Хост PostgreSQL (в Docker — имя сервиса) |
| `DB_PORT` | `5432` | Порт PostgreSQL |
| `REDIS_URL` | _(пусто)_ | URL Redis (`redis://host:6379/0`). При отсутствии кэш отключён |
| `ANALYTICS_CACHE_TTL_SECONDS` | `30` | TTL кэша аналитических запросов (секунды) |
| `USER_CACHE_TTL_SECONDS` | `60` | TTL кэша пользователей (секунды) |
| `TELEGRAM_SESSION_STRING` | _(пусто)_ | User-сессия Telethon в виде base64-строки |
| `PIPELINE_INTERVAL_MINUTES` | `1` | Интервал запуска воркера в минутах |
| `REPROCESS_BATCH_SIZE` | `50` | Макс. упоминаний без ML-меток за один прогон переобработки |
| `WORKERS` | `4` | Количество Gunicorn-воркеров (2×CPU+1 для IO-bound) |
| `DB_POOL_SIZE` | `5` | Размер пула соединений SQLAlchemy на один воркер |
| `DB_MAX_OVERFLOW` | `10` | Дополнительные соединения сверх DB_POOL_SIZE |
| `DB_POOL_TIMEOUT` | `30` | Таймаут ожидания свободного соединения (секунды) |
| `ALLOWED_ORIGINS` | `http://localhost,...` | CORS: список разрешённых origin через запятую |

> ⚠️ При изменении `WORKERS` пересчитайте `DB_POOL_SIZE`:
> `WORKERS × (DB_POOL_SIZE + DB_MAX_OVERFLOW) ≤ postgres max_connections (100)`.
> Значения по умолчанию: 4 × (5 + 10) = 60 соединений.

### Только для CI/CD

| Переменная | Описание |
|---|---|
| `DEPLOY_HOST` | IP или hostname production-сервера |
| `DEPLOY_USER` | Пользователь SSH |
| `SSH_PRIVATE_KEY` | Приватный SSH-ключ для деплоя |

> Проверку обязательных переменных перед деплоем выполняет [`scripts/check_env.sh`](scripts/check_env.sh).

---

## Модель данных

### Ключевые сущности и связи

```
Project (проект мониторинга)
 ├── Brand (бренд)
 │    ├── BrandKeyword        — ключевые слова для матчинга
 │    ├── BrandExclusion      — стоп-слова (игнорировать совпадения)
 │    ├── BrandRiskKeyword    — слова-триггеры повышенного риска
 │    ├── BrandPositiveKeyword— слова явного позитивного контекста
 │    ├── AlertRule           — правила spike-алертов
 │    └── Mention             — упоминания бренда
 │         └── MentionCluster — семантический кластер (pgvector)
 ├── Source (источник: telegram / rss / web)
 │    └── Mention
 ├── Alert (сгенерированные алерты)
 └── Event (аудит-лог)
```

### Сущность Mention — центральный объект системы

| Поле | Тип | Описание |
|---|---|---|
| `external_id` | string | ID публикации в источнике (ключ дедупликации) |
| `text` / `title` | text | Сырой контент |
| `published_at` | timestamptz | Время публикации в источнике |
| `relevance_label` | string | `relevant` / `uncertain` / `irrelevant` |
| `relevance_score` | float [0–1] | Уверенность ML-модели в релевантности |
| `sentiment_label` | enum | `positive` / `neutral` / `negative` |
| `sentiment_score` | float [0–1] | Уверенность ML-модели в тональности |
| `embedding` | vector(384) | Эмбеддинг для кластеризации (pgvector) |
| `cluster_id` | uuid | FK → MentionCluster (инфоповод) |
| `fingerprint` | string | Хеш для нечёткой дедупликации |
| `is_duplicate` | bool | Помечено как дубль |
| `is_read` | bool | Прочитано оператором |

`relevance_label` и `sentiment_label` могут быть `NULL` сразу после сохранения — ML-пайплайн заполняет их асинхронно. Упоминания без меток автоматически переобрабатываются при следующем запуске воркера.

### Сущность AlertRule

| Поле | Описание |
|---|---|
| `threshold` | Количество упоминаний за окно для срабатывания |
| `window_seconds` | Размер временного окна подсчёта |
| `cooldown_seconds` | Минимальный интервал между повторными алертами (по умолчанию 3600 с) |
| `sentiment_filter` | Если задан — считать только упоминания заданной тональности |
| `last_fired_at` | UTC-метка последнего срабатывания (для cooldown) |

---

## Переходы состояний

### Alert

```
            ┌─────────────────────────────────────┐
            │                                     │
  [создан]  ▼     acknowledge()              resolve()
   ──────► FIRED ──────────────► ACKNOWLEDGED ──────────► RESOLVED
            │                                                 ▲
            └─────────────────── resolve() ──────────────────┘
```

| Переход | Условие | HTTP при нарушении |
|---|---|---|
| `FIRED → ACKNOWLEDGED` | Алерт в статусе FIRED | — |
| `ACKNOWLEDGED → ACKNOWLEDGED` | Идемпотентно, ошибки нет | — |
| `FIRED → RESOLVED` | Алерт в статусе FIRED | — |
| `ACKNOWLEDGED → RESOLVED` | Алерт в статусе ACKNOWLEDGED | — |
| `RESOLVED → *` | Запрещено | **409** `INVALID_STATE_TRANSITION` |

Переходы реализованы атомарно через `UPDATE WHERE status != RESOLVED`, что исключает TOCTOU race condition при конкурентных запросах. Логика в `repositories/alert.py`, HTTP-конвертация — в `services/alert.py`.

### Source.collector_status

```
  IDLE ──► RUNNING ──► IDLE        (успешный сбор)
                  └──► ERROR       (ошибка источника)
  DISABLED                         (отключён вручную)
```

Воркер выставляет `RUNNING` перед началом сбора и `IDLE` / `ERROR` по результату. `ERROR` + `error_message` позволяют диагностировать проблемные источники через `/sources` без погружения в логи.

---

## Основной сценарий работы

Полный цикл от добавления источника до алерта:

```
1. Настройка (однократно)
   POST /projects        → создать проект
   POST /brands          → добавить бренд + ключевые слова
   POST /sources         → подключить Telegram-канал / RSS / URL
   POST /alert-rules     → задать порог spike-алерта

2. Сбор данных (каждые PIPELINE_INTERVAL_MINUTES, автоматически)
   collector_worker      → опрашивает все активные Source
   Source.status: IDLE → RUNNING → IDLE/ERROR
   Mention сохраняются с relevance_label=NULL, sentiment_label=NULL

3. ML-обработка (тот же цикл воркера, после сбора)
   POST ml_service/predict/batch  → relevance + sentiment для новых упоминаний
   Mention.relevance_label / sentiment_label заполняются
   POST ml_service/embed          → embedding(384) → pgvector кластеризация

4. Алертинг (тот же цикл)
   spike_checker         → для каждого AlertRule считает упоминания за window_seconds
   Если count >= threshold И cooldown истёк:
     • Alert создаётся со статусом FIRED
     • AlertRule.last_fired_at обновляется атомарно (cooldown защита)
     • Frontend получает алерт через SSE / REST /alerts

5. Обработка алерта оператором
   PATCH /alerts/{id}/acknowledge  → FIRED → ACKNOWLEDGED (просмотрено)
   PATCH /alerts/{id}/resolve      → * → RESOLVED (закрыто)

6. Аналитика
   GET /analytics        → динамика упоминаний, тональность (кэш Redis 30 с)
   GET /mentions/clusters → инфоповоды (MentionCluster по pgvector)
```

---

## API

Полная интерактивная документация доступна после запуска:
- **Swagger UI**: `http://localhost:8000/docs`
- **ReDoc**: `http://localhost:8000/redoc`

### Основные группы эндпоинтов

| Префикс | Описание |
|---|---|
| `/auth` | Регистрация и аутентификация (JWT) |
| `/users` | Управление пользователями |
| `/projects` | Проекты мониторинга |
| `/brands` | Бренды внутри проектов |
| `/sources` | Источники (Telegram, RSS, Web) |
| `/mentions` | Упоминания брендов |
| `/mentions/clusters` | Кластеры упоминаний (pgvector) |
| `/alerts` | Активные алерты |
| `/alert-rules` | Правила алертинга (cooldown, пороги, spike) |
| `/analytics` | Аналитика по упоминаниям и тональности (кэшируется в Redis) |
| `/events` | Лог событий системы (аудит-трейл) |
| `/health` | Состояние компонентов (БД, ML-сервис) |
| `/collector` | Ручной запуск сбора из источника |
| `/pipeline` | Ручной запуск ML-пайплайна |

ML-инференс выполняется отдельным ML-сервисом. Бэкенд обращается к нему через `ML_API_URL` (`services/ml_client.py`). При недоступности ML-сервиса упоминания сохраняются без меток и переобрабатываются автоматически при восстановлении.

### Аутентификация

Все эндпоинты (кроме `/auth`, `/ping`, `/`) требуют JWT `Bearer`-токена:

```http
Authorization: Bearer <access_token>
```

---

## Тестирование (Backend)

### Запуск тестов

```bash
pytest tests/ -v
```

### Запуск с отчётом покрытия

```bash
pytest tests/ --cov=services --cov=repositories --cov=routers \
    --cov-report=term-missing --cov-report=html
```

### Что покрыто и как проверяются бизнес-правила

| Файл | Что проверяет | Ключевые бизнес-правила |
|---|---|---|
| [`tests/test_pipeline.py`](tests/test_pipeline.py) | ML-пайплайн | Дедупликация по fingerprint; упоминания с `relevance_label=NULL` попадают в переобработку; тональность не проставляется нерелевантным упоминаниям |
| [`tests/test_spike_checker.py`](tests/test_spike_checker.py) | Детектор аномалий | Алерт не создаётся повторно во время cooldown; порог считается только по релевантным упоминаниям в заданном окне; cooldown обновляется атомарно |
| [`tests/test_alert_transitions.py`](tests/test_alert_transitions.py) | FSM переходов состояний Alert | `RESOLVED → *` возвращает HTTP 409; `FIRED → ACKNOWLEDGED` идемпотентно; `ACKNOWLEDGED → RESOLVED` работает корректно |
| [`tests/test_api_contracts.py`](tests/test_api_contracts.py) | HTTP-контракты | Pydantic-схемы не пропускают невалидные данные; эндпоинты возвращают ожидаемые статус-коды и структуры ответов |

**Стратегия тестирования:** все внешние зависимости (БД, ML-сервис, Redis) мокируются через `unittest.mock` — тесты изолированы и не требуют поднятого PostgreSQL. Бизнес-инварианты проверяются на уровне сервисного слоя, а не через HTTP, что делает тесты устойчивыми к изменениям роутинга. Запуск тестов в CI на каждый MR гарантирует, что изменения в пайплайне или FSM не сломают уже работающие сценарии.

### Линтинг

```bash
flake8 .
black --check .
isort --check-only --diff .
mypy app/ core/ models/ schemas/ --ignore-missing-imports
```

---

## CI/CD

Пайплайн реализован через GitLab CI ([`.gitlab-ci.yml`](.gitlab-ci.yml)).

| Стадия | Триггер | Описание |
|---|---|---|
| `validate` | MR, schedule | Параллельный линтинг: flake8, black, isort, mypy |
| `test` | MR, schedule | Unit-тесты с отчётом покрытия (Cobertura) |
| `preflight` | push в main | Проверка обязательных переменных среды |
| `build` | push в main | Сборка Docker-образа через Kaniko, публикация в GitLab Registry |
| `deploy` | push в main | Деплой на production по SSH с автоматическим rollback |

**Деплой:**

1. `docker compose pull` — загрузка нового образа
2. `docker compose up -d --wait --wait-timeout 120` — запуск с ожиданием health check
3. При неудаче health check — автоматический откат на предыдущий образ
4. Внешняя верификация: `curl http://$DEPLOY_HOST:8000/health` (10 попыток × 5 сек)

---

## Миграции базы данных

```bash
# Применить все миграции
alembic upgrade head

# Откатить последнюю миграцию
alembic downgrade -1

# Сгенерировать новую миграцию
alembic revision --autogenerate -m "описание изменений"

# Текущая версия схемы
alembic current
```

Миграции выполняются автоматически при старте контейнера `app` (см. [`scripts/start.sh`](scripts/start.sh)).

---

## Ограничения и планы

1. **Масштабирование воркеров** — один `collector_worker`. Горизонтальное масштабирование потребует distributed lock (Redis Redlock или PostgreSQL advisory locks).
2. **Аутентификация** — JWT без refresh-токена и blacklist. При компрометации токен действует до истечения (24 ч). Рекомендуется добавить blacklist в Redis.
3. **Retention событий** — таблица `events` не имеет TTL. Рекомендуется cron-архивация (хранить последние 90 дней).
4. **Cursor-pagination** — часть эндпоинтов использует `OFFSET/LIMIT`. При миллионах записей нужна миграция на cursor-based pagination.

Полный список решений и компромиссов — в [ARCHITECTURE.md](ARCHITECTURE.md).

---

# Frontend

**Frontend by Artem Maratkanov, URLyata team**

## Технологический стек (Frontend)

| Компонент | Технология |
|---|---|
| Фреймворк | Next.js 15 (App Router, Turbopack) |
| UI-библиотека | React 19 |
| Компоненты | shadcn/ui (Radix UI primitives) |
| Стили | Tailwind CSS v4 |
| Графики | Recharts 2.15 |
| HTTP-клиент | Axios 1.13 |
| SSE | fetch-event-source |
| Push-уведомления | Web Push API + Service Worker |
| Язык | TypeScript 5 |
| Тесты | Vitest 3.2 + React Testing Library |
| Сборка | Docker (standalone output) |
| CI/CD | GitLab CI |

**Основные разделы приложения:**

| Раздел | Путь | Описание |
|---|---|---|
| Лента | `/dashboard` | Поток упоминаний с фильтрами по тональности, релевантности, дате и источнику |
| Аналитика | `/dashboard/analytic` | Графики динамики, распределение тональности, KPI |
| Алерты | `/dashboard/alert` | Управление спайк-алертами и правилами уведомлений |
| Здоровье бренда | `/dashboard/health` | Репутационные метрики и системная статистика |
| Аудит | `/dashboard/audit` | Лог действий пользователя |
| Настройки | `/dashboard/settings` | Управление брендами, источниками и проектом |

---

## Структура проекта (Frontend)

```
frontend/
├── public/
│   ├── manifest.json          # PWA манифест
│   └── sw.js                  # Service Worker для push-уведомлений
├── src/
│   ├── app/                   # Next.js App Router
│   │   ├── layout.tsx         # Корневой layout (шрифты, провайдеры)
│   │   ├── page.tsx           # Главная страница (проверка авторизации + редирект)
│   │   ├── auth/              # Модуль авторизации (вход / регистрация)
│   │   ├── dashboard/         # Основное приложение (защищённая зона)
│   │   │   ├── page.tsx       # Дашборд — лента упоминаний
│   │   │   ├── alert/         # Управление алертами
│   │   │   ├── analytic/      # Аналитика и графики
│   │   │   ├── audit/         # Лог аудита действий
│   │   │   ├── health/        # Мониторинг здоровья бренда
│   │   │   └── settings/      # Настройки пользователя и проекта
│   │   ├── api/               # Клиентские функции вызовов бэкенда
│   │   │   ├── alerts.ts      # CRUD алертов
│   │   │   ├── analytic.ts    # Аналитические данные
│   │   │   ├── brands.ts      # Управление брендами/проектами
│   │   │   ├── mentions.ts    # Лента и фильтрация упоминаний
│   │   │   └── ...
│   │   └── config/            # Конфигурация и типы для каждого домена
│   ├── components/            # React-компоненты
│   │   ├── mention-card.tsx        # Карточка упоминания
│   │   ├── mentions-feed.tsx       # Лента упоминаний с пагинацией
│   │   ├── brand-context.tsx       # Контекст активного бренда
│   │   ├── alert-context.tsx       # Контекст состояния алертов
│   │   ├── analytic/              # Компоненты аналитики (графики, KPI)
│   │   ├── health/                # Компоненты здоровья бренда
│   │   └── ui/                    # Базовые UI-примитивы (shadcn/ui)
│   └── lib/
│       ├── push.ts            # Web Push подписка
│       └── utils.ts           # Общие хелперы
├── Dockerfile
├── docker-compose.yml
├── next.config.ts
└── vitest.config.ts
```

---

## Переменные окружения (Frontend)

Создайте `.env.local` в корне `frontend/`:

```env
# URL бэкенда (обязательно)
NEXT_PUBLIC_API_URL=http://localhost:8000

# VAPID-ключ для Web Push уведомлений (опционально)
NEXT_PUBLIC_VAPID_PUBLIC_KEY=your_vapid_public_key
```

---

## Запуск (Frontend)

```bash
# Установка зависимостей
npm install

# Dev-режим
npm run dev

# Production-сборка
npm run build
npm run start

# Docker
docker compose up --build
```

---

## Тестирование (Frontend)

```bash
# Unit-тесты
npm run test

# С отчётом покрытия
npm run test -- --coverage

# Watch-режим
npm run test -- --watch
```

Тесты — **Vitest** + **React Testing Library**. Конфигурация — `vitest.config.ts`.

---

## Архитектурные решения Frontend

**Управление состоянием**

- `BrandContext` — активный бренд, доступен через `useBrand()` по всему приложению.
- `AlertContext` — состояние алертов для счётчиков и уведомлений.
- Серверное состояние хранится в компонентном `useState`; глобальный state-manager не используется намеренно.

**API-слой**

Все вызовы бэкенда сгруппированы в `src/app/api/` по доменам. Axios-инстанс в `src/app/config/axios.ts` автоматически подставляет JWT из `localStorage`.

**Push-уведомления и PWA**

`lib/push.ts` оформляет подписку через `PushManager`. `public/sw.js` обрабатывает push-события и показывает нативные уведомления браузера. `public/manifest.json` делает приложение устанавливаемым на мобильных устройствах.

---

# ML-сервис

## Технологический стек (ML)

| Компонент | Технология |
|---|---|
| Web-фреймворк | FastAPI 0.135 + Uvicorn |
| Релевантность | TF-IDF (word + char n-grams) + Logistic Regression (scikit-learn 1.8) |
| Тональность | Fine-tuned BERT (`seara/rubert-tiny2-russian-sentiment`) или TF-IDF + LR |
| Эмбеддинги | sentence-transformers 3.4 (`paraphrase-multilingual-MiniLM-L12-v2`, dim=384) |
| Трансформеры | Hugging Face transformers 4.51 + safetensors |
| Данные | pandas 3.0, pyarrow (Parquet) |
| Валидация | Pydantic v2 |
| Python | 3.12 |

---

## Модели

### Релевантность

**TF-IDF (word + char n-grams) + Logistic Regression**

- Word n-grams (1–2), `max_features=80 000`
- Char n-grams (2–4), `max_features=50 000` — улучшают работу с морфологией русского языка
- `class_weight="balanced"`, `C=2.0`
- Метрики на тесте: **precision 0.642 / recall 0.852 / F1 0.732** при threshold 0.70

Трёхзонная классификация снижает ложно-позитивные срабатывания алертов:

| Метка | Условие |
|---|---|
| `relevant` | `relevance_score >= 0.70` |
| `uncertain` | `0.55 <= score < 0.70` |
| `irrelevant` | `score < 0.55` |

### Тональность

**Основной путь (при наличии fine-tuned BERT):** `seara/rubert-tiny2-russian-sentiment`, truncation до 256 токенов.

**Fallback:** TF-IDF + LR (аналогично релевантности, `C=3.0`).

**Rule-based override** (`sentiment_rules.py`): если модель предсказала `neutral` или `confidence < 0.60`, применяются паттерны для явных сигналов (штрафы, сбои, рекордные показатели). Повышает точность на маркерных публикациях до `score=0.85`.

Тональность вычисляется **только для релевантных постов** — нерелевантные не засоряют статистику.

### Эмбеддинги

`paraphrase-multilingual-MiniLM-L12-v2` генерирует 384-мерные векторы для кластеризации похожих упоминаний. Хранятся в PostgreSQL + pgvector на стороне бэкенда.

---

## API ML-сервиса

Базовый URL: `ML_API_URL` (по умолчанию `http://localhost:8001`)

### `POST /predict`

```json
// Запрос
{ "text": "Текст публикации", "title": "Заголовок" }

// Ответ
{
  "relevant": true,
  "relevance_label": "relevant",
  "relevance_score": 0.87,
  "is_uncertain": false,
  "sentiment_label": "positive",
  "sentiment_score": 0.91,
  "top_features": [
    { "word": "скидка", "weight": 0.4321 }
  ]
}
```

### `POST /predict/batch`

Пакетное предсказание до 100 текстов за один запрос.

```json
{ "items": [{ "text": "...", "title": "..." }, ...] }
```

### `POST /embed`

```json
// Запрос
{ "text": "...", "title": "..." }
// Ответ
{ "embedding": [0.123, -0.456, ...] }  // dim=384
```

### `POST /feedback`

Поправка аналитика. При накоплении порогового количества (по умолчанию 50) автоматически запускается переобучение.

```json
{
  "mention_id": "uuid",
  "field": "sentiment",
  "predicted": "neutral",
  "correct": "negative",
  "title": "...",
  "text": "..."
}
```

### `POST /retrain`

Ручной запуск переобучения в фоне. Модель горячо заменяется без перезапуска сервиса.

### `GET /retrain/status`

Статус переобучения, количество поправок, порог автозапуска.

### `PATCH /retrain/config`

```json
{ "auto_retrain_threshold": 100 }
```

### `GET /health`

```json
{
  "status": "ok",
  "models_loaded": ["relevance", "sentiment"],
  "embed_model_loaded": true,
  "model_version": "v1.2",
  "sentiment_type": "bert",
  "metrics": { ... },
  "feedback": { "total": 42, "degradation_alert": false }
}
```

`status: "degraded"` — если хотя бы одна модель не загружена.

### `GET /model-card`

Карточка модели: подход, протестированные альтернативы, метрики, известные ограничения, описание feedback-loop.

---

## Обучение моделей

```bash
cd ml/

# Подготовка данных
python prepare_data.py
python prepare_banking_data.py  # доменные данные

# Обучение TF-IDF моделей (→ models/relevance.pkl, models/sentiment.pkl)
python train.py

# Fine-tuning BERT для тональности (→ models/bert-sentiment/)
python finetune_bert.py
```

---

## Фидбек и онлайн-переобучение

1. Аналитик видит ошибку в интерфейсе → отправляет поправку через `POST /feedback`
2. Поправка сохраняется в `data/feedback.csv`
3. При достижении порога запускается автопереобучение в фоне
4. Переобученная модель **горячо заменяется в памяти** без перезапуска

**Обнаружение деградации:** если темп поправок за последние 7 дней превышает 2× темп за предыдущие 23 дня → `degradation_alert: true` в `/health`.

> Онлайн-retrain переключает тональность на TF-IDF (BERT нельзя быстро переобучить без GPU). Полный refresh BERT — вручную через `finetune_bert.py`.

---

## Структура проекта (ML)

```
ml/
├── api.py                    # FastAPI-приложение (все эндпоинты)
├── train.py                  # Обучение TF-IDF моделей
├── finetune_bert.py          # Fine-tuning BERT для тональности
├── prepare_data.py           # Подготовка обучающих данных
├── prepare_banking_data.py   # Доменные данные (банки)
├── sentiment_rules.py        # Rule-based паттерны тональности
├── tests/
│   └── test_api.py           # Unit-тесты API-эндпоинтов
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── nginx/                    # Reverse proxy
└── certbot/                  # Let's Encrypt
```

Директории вне репозитория (создаются при обучении):
- `models/` — обученные модели (`*.pkl`, `bert-sentiment/`, `manifest.json`)
- `data/` — датасеты (`train.parquet`, `test.parquet`, `feedback.csv`)

---

## Запуск ML-сервиса

```bash
cd ml/

# Docker
docker compose up -d

# Локально
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python train.py   # нужны данные в data/
python api.py     # запускает на port 8001
```

```bash
# Проверка
curl http://localhost:8001/health

curl -X POST http://localhost:8001/predict \
  -H "Content-Type: application/json" \
  -d '{"text": "Отличный сервис, всем рекомендую!"}'
```

### Тестирование ML

```bash
pytest tests/ -v
pytest tests/ --cov=. --cov-report=term-missing
```
