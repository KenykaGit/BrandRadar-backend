# =============================================================================
# Multi-stage Dockerfile для FastAPI приложения
# =============================================================================
# Stage 1 (builder): устанавливаем зависимости в изолированный префикс
# Stage 2 (runtime): минимальный образ только с кодом и зависимостями, без pip
# =============================================================================

# ===== Stage 1: Builder =====
# Используем тот же базовый образ что и runtime, чтобы бинарники были совместимы
FROM python:3.12-slim AS builder

WORKDIR /build

# Устанавливаем зависимости в отдельный префикс /install — не загрязняем системный Python.
# Этот слой кэшируется: повторная сборка без изменений requirements.txt будет мгновенной.
COPY requirements.txt ./
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# ===== Stage 2: Runtime =====
FROM python:3.12-slim AS runtime

# Устанавливаем curl для HEALTHCHECK и postgresql-client для psql в start.sh.
# postgresql-client нужен для надёжной проверки таблицы alembic_version
# напрямую в Postgres без парсинга вывода alembic CLI.
# Очищаем apt-кэш в той же RUN команде чтобы не раздувать слой.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl postgresql-client \
    && rm -rf /var/lib/apt/lists/*

# Создаём непривилегированного пользователя — приложение не должно работать от root
# -r: системный пользователь (без домашней директории и пароля)
# -s /sbin/nologin: запрещаем интерактивный вход
RUN groupadd -r appuser \
    && useradd -r -g appuser -d /app -s /sbin/nologin appuser

# Переносим зависимости из builder-стадии — pip и dev-инструменты не попадают в образ
COPY --from=builder /install /usr/local

WORKDIR /app

# Копируем только исходный код приложения — не копируем тесты, конфиги CI, документацию
# (входит в .dockerignore, но явное перечисление делает намерения очевидными)
COPY app/ ./app/
COPY core/ ./core/
COPY infrastructure/ ./infrastructure/
COPY models/ ./models/
COPY repositories/ ./repositories/
COPY routers/ ./routers/
COPY schemas/ ./schemas/
COPY services/ ./services/
COPY worker/ ./worker/
COPY alembic/ ./alembic/
COPY alembic.ini ./alembic.ini
COPY scripts/start.sh ./scripts/start.sh
COPY scripts/start_worker.sh ./scripts/start_worker.sh
COPY scripts/reprocess_ml.py ./scripts/reprocess_ml.py
# Gunicorn конфигурация с post_fork hook для OTel реинициализации в worker-процессах
COPY gunicorn_conf.py ./gunicorn_conf.py

# Переключаемся на непривилегированного пользователя до запуска процесса
USER appuser

EXPOSE 8000

# /ping — лёгкий эндпоинт без обращения к БД; не ложно-негативит при проблемах с postgres
# start_period 60s: даём время на миграции + seed при первом запуске
# Healthcheck работает по HTTP внутри контейнера — HTTPS-терминация на уровне nginx
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -f http://localhost:8000/ping || exit 1

CMD ["sh", "scripts/start.sh"]
