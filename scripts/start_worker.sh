#!/bin/sh
# Скрипт запуска collector-worker контейнера.
# Миграции НЕ выполняются — они запускаются только в API-контейнере (start.sh).
# Worker стартует только после того, как API-контейнер прошёл healthcheck,
# что гарантирует наличие актуальной схемы БД (depends_on в docker-compose.yml).

set -e

echo "Starting collector worker..."
exec python -m worker.main
