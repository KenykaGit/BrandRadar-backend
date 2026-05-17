#!/bin/sh
# Скрипт запуска API-контейнера.
# Сначала применяет Alembic-миграции, затем запускает Gunicorn + Uvicorn workers.
set -e

echo "Running database migrations..."

# Миграция 0001 написана идемпотентно (CREATE TABLE IF NOT EXISTS,
# DO...EXCEPTION для ENUM-типов) — безопасна при повторном запуске.
#
# Если alembic_version отсутствует (legacy БД или прерванный деплой),
# upgrade head выполнит 0001: все объекты будут пропущены если уже существуют,
# и alembic_version будет зафиксирована.
#
# Если alembic_version присутствует — upgrade head применит только новые ревизии.
alembic upgrade head

echo "Starting application..."

# Количество воркеров берётся из env, по умолчанию 4.
# Формула: 2 * CPU + 1 — классика для CPU-bound. Для IO-bound FastAPI (asyncio)
# достаточно 2-4 воркеров, т.к. нагрузка идёт через event-loop, а не threads.
# Gunicorn обеспечивает supervisor: при падении одного воркера остальные продолжают работу.
WORKERS="${WORKERS:-4}"

exec gunicorn app.main:app \
    --config gunicorn_conf.py \
    --worker-class uvicorn.workers.UvicornWorker \
    --workers "${WORKERS}" \
    --bind 0.0.0.0:8000 \
    --timeout 120 \
    --graceful-timeout 30 \
    --keep-alive 5 \
    --forwarded-allow-ips='*' \
    --access-logfile - \
    --error-logfile -
