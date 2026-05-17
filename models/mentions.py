from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database import Base, TimestampMixin

if TYPE_CHECKING:
    from . import Brand, Source


class Sentiment(str, enum.Enum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"


class Mention(TimestampMixin, Base):
    """
    Единица контента — одна публикация / пост / статья.
    Содержит как сырой текст, так и ML-предсказания.
    """

    __tablename__ = "mentions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    brand_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("brands.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"),
        nullable=False,
    )

    # --- контент ---
    external_id: Mapped[str] = mapped_column(
        String(512),
        nullable=False,
        comment="ID публикации в источнике (для дедупликации)",
    )
    url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str | None] = mapped_column(String(512))
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    # --- ML-предсказания ---
    relevance_label: Mapped[str | None] = mapped_column(
        String(64),
        comment="relevant / irrelevant",
    )
    relevance_score: Mapped[float | None] = mapped_column(Float)

    sentiment_label: Mapped[Sentiment | None] = mapped_column(
        # values_callable гарантирует хранение .value (строчные буквы) вместо .name (заглавные)
        Enum(Sentiment, name="sentiment_enum", values_callable=lambda obj: [e.value for e in obj]),
    )
    sentiment_score: Mapped[float | None] = mapped_column(Float)

    cluster_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("mention_clusters.id", ondelete="SET NULL"),
    )

    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(384),
        comment="Эмбеддинг текста (paraphrase-multilingual-MiniLM-L12-v2)",
    )

    ml_metadata: Mapped[dict | None] = mapped_column(
        JSONB,
        comment="Дополнительные ML-фичи: embedding id, risk score и т.д.",
    )

    is_duplicate: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )
    is_read: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="Упоминание помечено как прочитанное",
    )
    fingerprint: Mapped[str | None] = mapped_column(
        String(128),
        comment="Хеш контента для дедупликации (simhash / minhash)",
    )

    brand: Mapped[Brand] = relationship(back_populates="mentions")
    source: Mapped[Source] = relationship(back_populates="mentions")
    cluster: Mapped[MentionCluster | None] = relationship(back_populates="mentions")

    __table_args__ = (
        # дедупликация в рамках проекта и источника
        UniqueConstraint(
            "source_id",
            "external_id",
            name="uq_mention_source_external",
        ),
        Index("ix_mention_brand_published", "brand_id", "published_at"),
        Index("ix_mention_sentiment", "brand_id", "sentiment_label"),
        Index("ix_mention_relevance", "brand_id", "relevance_label", "relevance_score"),
        Index("ix_mention_cluster", "cluster_id"),
        Index("ix_mention_is_read", "brand_id", "is_read"),
        CheckConstraint(
            "relevance_score IS NULL OR (relevance_score >= 0 AND relevance_score <= 1)",
            name="ck_relevance_score_range",
        ),
        CheckConstraint(
            "sentiment_score IS NULL OR (sentiment_score >= 0 AND sentiment_score <= 1)",
            name="ck_sentiment_score_range",
        ),
    )


class MentionCluster(TimestampMixin, Base):
    """Семантический кластер — группа похожих упоминаний (инфоповод)."""

    __tablename__ = "mention_clusters"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str | None] = mapped_column(
        Text,
        comment="Авто-сгенерированное название кластера",
    )
    summary: Mapped[str | None] = mapped_column(Text)
    mention_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    centroid: Mapped[list[float] | None] = mapped_column(
        Vector(384),
        comment="Центроид кластера — среднее эмбеддингов всех упоминаний",
    )

    mentions: Mapped[list[Mention]] = relationship(back_populates="cluster")
