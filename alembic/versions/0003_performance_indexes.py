"""Индексы для оптимизации производительности.

Добавляет составные и специализированные индексы для наиболее
нагруженных запросов:
  - Лента упоминаний с фильтрацией по is_duplicate
  - Аналитические агрегации по sentiment и relevance
  - Поиск по fingerprint при дедупликации
  - pg_trgm GIN индекс для полнотекстового ILIKE поиска (требует pg_trgm)
  - Кластеры по project_id + last_seen_at

Revision ID: 0003
Revises: 0002
Create Date: 2026-03-16

ВАЖНО: CREATE INDEX CONCURRENTLY нельзя выполнять внутри транзакции (ограничение
PostgreSQL). Проблему решаем явным COMMIT перед DDL-операторами — после COMMIT
соединение переходит в состояние без активной транзакции, и PostgreSQL принимает
CONCURRENTLY. Alembic при transaction_per_migration=True вызывает BEGIN только
перед фиксацией версии в alembic_version, поэтому явный COMMIT безопасен.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | tuple | None = None
depends_on: str | tuple | None = None

# Список DDL-выражений для CREATE INDEX (CONCURRENTLY) в правильном порядке.
# pg_trgm должно быть создано до GIN-индексов по trgm_ops.
_UPGRADE_STATEMENTS: list[str] = [
    # Индекс для создания ленты упоминаний: brand_id + is_duplicate + published_at.
    # Покрывает самый частый паттерн WHERE brand_id=? AND is_duplicate=FALSE
    # ORDER BY published_at DESC — без этого Postgres делает Seq Scan + Sort.
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_mention_feed "
    "ON mentions (brand_id, is_duplicate, published_at DESC)",

    # Индекс для аналитических агрегаций: GROUP BY / FILTER по sentiment + relevance.
    # Используется в /analytics/summary, /analytics/sentiment, /analytics/risk.
    # Partial index (WHERE is_duplicate=FALSE) исключает дубликаты из индекса.
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_mention_analytics "
    "ON mentions (brand_id, relevance_label, sentiment_label) "
    "WHERE is_duplicate = FALSE",

    # Индекс для поиска дубликатов по fingerprint (run_pipeline → ingest).
    # Без него каждый новый ingest делает Seq Scan по brand_id + fingerprint.
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_mention_fingerprint "
    "ON mentions (brand_id, fingerprint) "
    "WHERE fingerprint IS NOT NULL AND is_duplicate = FALSE",

    # Индекс для count_in_window (spike-детекция) — частый запрос в scheduler.
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_mention_spike_window "
    "ON mentions (brand_id, published_at) "
    "WHERE is_duplicate = FALSE",

    # Составной индекс кластеров: list_by_project с сортировкой по last_seen_at.
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_cluster_project_lastseen "
    "ON mention_clusters (project_id, last_seen_at DESC NULLS LAST)",

    # pg_trgm GIN индексы для полнотекстового ILIKE поиска по title и text.
    # Расширение pg_trgm входит в стандартную поставку PostgreSQL.
    # Без этих индексов ILIKE '%query%' выполняет Seq Scan по всей таблице.
    "CREATE EXTENSION IF NOT EXISTS pg_trgm",

    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_mention_title_trgm "
    "ON mentions USING gin (title gin_trgm_ops) "
    "WHERE title IS NOT NULL",

    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_mention_text_trgm "
    "ON mentions USING gin (text gin_trgm_ops)",

    # Покрывающий partial-индекс для hide_read=True фильтра в ленте.
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_mention_unread_feed "
    "ON mentions (brand_id, published_at DESC) "
    "WHERE is_duplicate = FALSE AND is_read = FALSE",
]

_DOWNGRADE_STATEMENTS: list[str] = [
    "DROP INDEX CONCURRENTLY IF EXISTS ix_mention_unread_feed",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_mention_text_trgm",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_mention_title_trgm",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_cluster_project_lastseen",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_mention_spike_window",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_mention_fingerprint",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_mention_analytics",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_mention_feed",
]


def _run_statements_outside_transaction(statements: list[str]) -> None:
    """Выполняет DDL-операторы вне транзакционного контекста.

    CREATE INDEX CONCURRENTLY и DROP INDEX CONCURRENTLY запрещены PostgreSQL
    внутри транзакции. Решение: явный COMMIT закрывает текущую транзакцию
    Alembic на уровне DBAPI, после чего соединение оказывается в состоянии
    без активной транзакции и принимает CONCURRENTLY-операторы.

    Так как Alembic при transaction_per_migration=True обновляет alembic_version
    в автоматической BEGIN/COMMIT-обёртке уже после выхода из функции upgrade(),
    явный COMMIT внутри функции не нарушает согласованность версионирования.
    """
    conn = op.get_bind()

    # Явно завершаем транзакцию, открытую Alembic/asyncpg.
    # После COMMIT соединение не имеет активной транзакции —
    # следующие операторы выполняются в режиме autocommit (каждый сам по себе).
    conn.execute(sa.text("COMMIT"))

    for statement in statements:
        conn.execute(sa.text(statement))


def upgrade() -> None:
    _run_statements_outside_transaction(_UPGRADE_STATEMENTS)


def downgrade() -> None:
    _run_statements_outside_transaction(_DOWNGRADE_STATEMENTS)
