"""Позитивные ключевые слова бренда.

Добавляет таблицу brand_positive_keywords — аналог brand_risk_keywords,
но с противоположным эффектом: присутствие таких слов в тексте упоминания
сигнализирует о явном позитивном контексте.

Revision ID: 0004
Revises: 0003
Create Date: 2026-03-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | tuple | None = None
depends_on: str | tuple | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS brand_positive_keywords (
            id UUID NOT NULL,
            brand_id UUID NOT NULL,
            value TEXT NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT fk_brand_positive_keyword_brand FOREIGN KEY (brand_id)
                REFERENCES brands (id) ON DELETE CASCADE,
            CONSTRAINT uq_brand_positive_keyword UNIQUE (brand_id, value)
        )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_brand_positive_keyword_brand_id "
        "ON brand_positive_keywords (brand_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS brand_positive_keywords")
