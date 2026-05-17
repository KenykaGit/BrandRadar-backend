"""Добавляет поле is_read в таблицу mentions.

Revision ID: 0002
Revises: 0001
Create Date: 2026-03-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | tuple | None = None
depends_on: str | tuple | None = None


def upgrade() -> None:
    op.add_column(
        "mentions",
        sa.Column(
            "is_read",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
            comment="Упоминание помечено как прочитанное",
        ),
    )
    op.create_index("ix_mention_is_read", "mentions", ["brand_id", "is_read"])


def downgrade() -> None:
    op.drop_index("ix_mention_is_read", table_name="mentions")
    op.drop_column("mentions", "is_read")
