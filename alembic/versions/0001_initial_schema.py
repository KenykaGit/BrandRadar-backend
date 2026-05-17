"""Начальная схема базы данных.

Создаёт все таблицы из моделей SQLAlchemy:
  users, projects, brands, brand_keywords, brand_exclusions, brand_risk_keywords,
  sources, mentions, mention_clusters, alerts, alert_rules,
  events, event_keywords, health_checks.

Revision ID: 0001
Revises:
Create Date: 2026-03-16

ВАЖНО: Все DDL-операции написаны идемпотентно (IF NOT EXISTS / DO...EXCEPTION)
чтобы миграция была безопасна при повторном запуске — например, если предыдущий
запуск был прерван или alembic_version не была зафиксирована.
"""

from __future__ import annotations

from alembic import op

# Идентификаторы ревизии
revision: str = "0001"
down_revision: str | None = None
branch_labels: str | tuple | None = None
depends_on: str | tuple | None = None


def upgrade() -> None:
    # Расширение pgvector обязательно для поля Vector(384) в mentions и mention_clusters.
    # CREATE EXTENSION IF NOT EXISTS — идемпотентно, не упадёт при повторном запуске.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # -----------------------------------------------------------------------
    # ENUM-типы создаются явно — alembic autogenerate не всегда правильно
    # управляет их порядком при downgrade, поэтому делаем вручную.
    #
    # DO $$ BEGIN / EXCEPTION WHEN duplicate_object — идемпотентный способ
    # создания типов. Защищает от падения при повторном запуске миграции на БД,
    # где типы уже существуют (например, после rollback без downgrade).
    # Поддерживается всеми версиями PostgreSQL.
    # -----------------------------------------------------------------------
    op.execute("""
        DO $$ BEGIN
            CREATE TYPE source_type_enum AS ENUM ('telegram', 'rss', 'web');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$
    """)
    op.execute("""
        DO $$ BEGIN
            CREATE TYPE collector_status_enum AS ENUM ('idle', 'running', 'error', 'disabled');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$
    """)
    op.execute("""
        DO $$ BEGIN
            CREATE TYPE sentiment_enum AS ENUM ('positive', 'neutral', 'negative');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$
    """)
    op.execute("""
        DO $$ BEGIN
            CREATE TYPE alert_status_enum AS ENUM ('fired', 'acknowledged', 'resolved');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$
    """)
    op.execute("""
        DO $$ BEGIN
            CREATE TYPE event_level_enum AS ENUM ('debug', 'info', 'warning', 'error', 'critical');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$
    """)
    op.execute("""
        DO $$ BEGIN
            CREATE TYPE health_status_enum AS ENUM ('healthy', 'degraded', 'unhealthy');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$
    """)

    # -----------------------------------------------------------------------
    # Все таблицы создаются через IF NOT EXISTS — идемпотентность при
    # повторном запуске миграции на уже существующей схеме.
    # -----------------------------------------------------------------------

    # users
    op.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id UUID NOT NULL,
            email VARCHAR(256) NOT NULL,
            username VARCHAR(64) NOT NULL,
            password_hash VARCHAR(256) NOT NULL,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (email),
            UNIQUE (username)
        )
    """)

    # projects
    op.execute("""
        CREATE TABLE IF NOT EXISTS projects (
            id UUID NOT NULL,
            name VARCHAR(256) NOT NULL,
            description TEXT,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id)
        )
    """)

    # brands
    op.execute("""
        CREATE TABLE IF NOT EXISTS brands (
            id UUID NOT NULL,
            project_id UUID NOT NULL,
            name VARCHAR(256) NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT fk_brand_project FOREIGN KEY (project_id)
                REFERENCES projects (id) ON DELETE CASCADE,
            CONSTRAINT uq_brand_project_name UNIQUE (project_id, name)
        )
    """)

    # brand_keywords
    op.execute("""
        CREATE TABLE IF NOT EXISTS brand_keywords (
            id UUID NOT NULL,
            brand_id UUID NOT NULL,
            value TEXT NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT fk_brand_keyword_brand FOREIGN KEY (brand_id)
                REFERENCES brands (id) ON DELETE CASCADE,
            CONSTRAINT uq_brand_keyword UNIQUE (brand_id, value)
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_brand_keyword_brand_id ON brand_keywords (brand_id)"
    )

    # brand_exclusions
    op.execute("""
        CREATE TABLE IF NOT EXISTS brand_exclusions (
            id UUID NOT NULL,
            brand_id UUID NOT NULL,
            value TEXT NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT fk_brand_exclusion_brand FOREIGN KEY (brand_id)
                REFERENCES brands (id) ON DELETE CASCADE,
            CONSTRAINT uq_brand_exclusion UNIQUE (brand_id, value)
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_brand_exclusion_brand_id ON brand_exclusions (brand_id)"
    )

    # brand_risk_keywords
    op.execute("""
        CREATE TABLE IF NOT EXISTS brand_risk_keywords (
            id UUID NOT NULL,
            brand_id UUID NOT NULL,
            value TEXT NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT fk_brand_risk_keyword_brand FOREIGN KEY (brand_id)
                REFERENCES brands (id) ON DELETE CASCADE,
            CONSTRAINT uq_brand_risk_keyword UNIQUE (brand_id, value)
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_brand_risk_keyword_brand_id ON brand_risk_keywords (brand_id)"
    )

    # sources
    op.execute("""
        CREATE TABLE IF NOT EXISTS sources (
            id UUID NOT NULL,
            project_id UUID NOT NULL,
            source_type source_type_enum NOT NULL,
            name VARCHAR(256) NOT NULL,
            config JSONB NOT NULL DEFAULT '{}',
            is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            collector_status collector_status_enum NOT NULL DEFAULT 'idle',
            last_fetched_at TIMESTAMP WITH TIME ZONE,
            error_message TEXT,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT fk_source_project FOREIGN KEY (project_id)
                REFERENCES projects (id) ON DELETE CASCADE,
            CONSTRAINT uq_source_project_type_name UNIQUE (project_id, source_type, name)
        )
    """)

    # mention_clusters (до mentions — FK из mentions)
    op.execute("""
        CREATE TABLE IF NOT EXISTS mention_clusters (
            id UUID NOT NULL,
            project_id UUID NOT NULL,
            title TEXT,
            summary TEXT,
            mention_count INTEGER NOT NULL DEFAULT 0,
            first_seen_at TIMESTAMP WITH TIME ZONE,
            last_seen_at TIMESTAMP WITH TIME ZONE,
            centroid vector(384),
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT fk_mention_cluster_project FOREIGN KEY (project_id)
                REFERENCES projects (id) ON DELETE CASCADE
        )
    """)

    # mentions
    op.execute("""
        CREATE TABLE IF NOT EXISTS mentions (
            id UUID NOT NULL,
            brand_id UUID NOT NULL,
            source_id UUID NOT NULL,
            external_id VARCHAR(512) NOT NULL,
            url TEXT,
            title TEXT,
            text TEXT NOT NULL,
            author VARCHAR(512),
            published_at TIMESTAMP WITH TIME ZONE NOT NULL,
            relevance_label VARCHAR(64),
            relevance_score FLOAT,
            sentiment_label sentiment_enum,
            sentiment_score FLOAT,
            cluster_id UUID,
            embedding vector(384),
            ml_metadata JSONB,
            is_duplicate BOOLEAN NOT NULL DEFAULT FALSE,
            fingerprint VARCHAR(128),
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT fk_mention_brand FOREIGN KEY (brand_id)
                REFERENCES brands (id) ON DELETE CASCADE,
            CONSTRAINT fk_mention_source FOREIGN KEY (source_id)
                REFERENCES sources (id) ON DELETE CASCADE,
            CONSTRAINT fk_mention_cluster FOREIGN KEY (cluster_id)
                REFERENCES mention_clusters (id) ON DELETE SET NULL,
            CONSTRAINT uq_mention_source_external UNIQUE (source_id, external_id),
            CONSTRAINT ck_relevance_score_range CHECK (
                relevance_score IS NULL OR (relevance_score >= 0 AND relevance_score <= 1)
            ),
            CONSTRAINT ck_sentiment_score_range CHECK (
                sentiment_score IS NULL OR (sentiment_score >= 0 AND sentiment_score <= 1)
            )
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mention_brand_published ON mentions (brand_id, published_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mention_sentiment ON mentions (brand_id, sentiment_label)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mention_relevance ON mentions (brand_id, relevance_label, relevance_score)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mention_cluster ON mentions (cluster_id)"
    )

    # alerts
    op.execute("""
        CREATE TABLE IF NOT EXISTS alerts (
            id UUID NOT NULL,
            project_id UUID NOT NULL,
            brand_id UUID,
            cluster_id UUID,
            status alert_status_enum NOT NULL DEFAULT 'fired',
            title VARCHAR(512) NOT NULL,
            message TEXT,
            threshold INTEGER NOT NULL,
            window_seconds INTEGER NOT NULL,
            cooldown_seconds INTEGER NOT NULL DEFAULT 3600,
            actual_count INTEGER NOT NULL,
            fired_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            acknowledged_at TIMESTAMP WITH TIME ZONE,
            resolved_at TIMESTAMP WITH TIME ZONE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT fk_alert_project FOREIGN KEY (project_id)
                REFERENCES projects (id) ON DELETE CASCADE,
            CONSTRAINT fk_alert_brand FOREIGN KEY (brand_id)
                REFERENCES brands (id) ON DELETE SET NULL,
            CONSTRAINT fk_alert_cluster FOREIGN KEY (cluster_id)
                REFERENCES mention_clusters (id) ON DELETE SET NULL
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_alert_project_fired ON alerts (project_id, fired_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_alert_status ON alerts (status)"
    )

    # alert_rules
    op.execute("""
        CREATE TABLE IF NOT EXISTS alert_rules (
            id UUID NOT NULL,
            brand_id UUID NOT NULL,
            threshold INTEGER NOT NULL,
            window_seconds INTEGER NOT NULL DEFAULT 3600,
            cooldown_seconds INTEGER NOT NULL DEFAULT 3600,
            sentiment_filter sentiment_enum,
            is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            last_fired_at TIMESTAMP WITH TIME ZONE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT fk_alert_rule_brand FOREIGN KEY (brand_id)
                REFERENCES brands (id) ON DELETE CASCADE
        )
    """)

    # events
    op.execute("""
        CREATE TABLE IF NOT EXISTS events (
            id BIGSERIAL NOT NULL,
            project_id UUID,
            level event_level_enum NOT NULL,
            component VARCHAR(128) NOT NULL,
            message TEXT NOT NULL,
            payload JSONB,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT fk_event_project FOREIGN KEY (project_id)
                REFERENCES projects (id) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_event_project_created ON events (project_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_event_level ON events (level)"
    )

    # event_keywords
    op.execute("""
        CREATE TABLE IF NOT EXISTS event_keywords (
            id BIGSERIAL NOT NULL,
            event_id BIGINT NOT NULL,
            keyword VARCHAR(128) NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT fk_event_keyword_event FOREIGN KEY (event_id)
                REFERENCES events (id) ON DELETE CASCADE,
            CONSTRAINT uq_event_keywords_event_id_keyword UNIQUE (event_id, keyword)
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_event_keywords_event_id ON event_keywords (event_id)"
    )

    # health_checks
    op.execute("""
        CREATE TABLE IF NOT EXISTS health_checks (
            id UUID NOT NULL,
            component VARCHAR(128) NOT NULL,
            status health_status_enum NOT NULL,
            details JSONB,
            checked_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (component)
        )
    """)


def downgrade() -> None:
    # Удаляем таблицы в порядке, обратном порядку создания (учитывая FK-зависимости)
    op.execute("DROP TABLE IF EXISTS health_checks")
    op.execute("DROP TABLE IF EXISTS event_keywords")
    op.execute("DROP TABLE IF EXISTS events")
    op.execute("DROP TABLE IF EXISTS alert_rules")
    op.execute("DROP TABLE IF EXISTS alerts")
    op.execute("DROP TABLE IF EXISTS mentions")
    op.execute("DROP TABLE IF EXISTS mention_clusters")
    op.execute("DROP TABLE IF EXISTS sources")
    op.execute("DROP TABLE IF EXISTS brand_risk_keywords")
    op.execute("DROP TABLE IF EXISTS brand_exclusions")
    op.execute("DROP TABLE IF EXISTS brand_keywords")
    op.execute("DROP TABLE IF EXISTS brands")
    op.execute("DROP TABLE IF EXISTS projects")
    op.execute("DROP TABLE IF EXISTS users")

    # Удаляем ENUM-типы после таблиц
    op.execute("DROP TYPE IF EXISTS health_status_enum")
    op.execute("DROP TYPE IF EXISTS event_level_enum")
    op.execute("DROP TYPE IF EXISTS alert_status_enum")
    op.execute("DROP TYPE IF EXISTS sentiment_enum")
    op.execute("DROP TYPE IF EXISTS collector_status_enum")
    op.execute("DROP TYPE IF EXISTS source_type_enum")
