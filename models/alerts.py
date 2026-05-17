from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database import Base, TimestampMixin
from models.mentions import Sentiment


class AlertStatus(str, enum.Enum):
    FIRED = "fired"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


AlertSentiment = Sentiment


if TYPE_CHECKING:
    from . import Project


class Alert(TimestampMixin, Base):
    """
    Spike-алерт: генерируется, когда поток упоминаний превышает порог.
    Поддерживает cooldown, чтобы не спамить оператора.
    """

    __tablename__ = "alerts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    brand_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("brands.id", ondelete="SET NULL"),
    )
    cluster_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("mention_clusters.id", ondelete="SET NULL"),
    )

    status: Mapped[AlertStatus] = mapped_column(
        # values_callable гарантирует хранение .value (строчные буквы) вместо .name (заглавные)
        Enum(AlertStatus, name="alert_status_enum", values_callable=lambda obj: [e.value for e in obj]),
        default=AlertStatus.FIRED,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    message: Mapped[str | None] = mapped_column(Text)
    threshold: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="Порог (кол-во упоминаний за окно), при котором сработал алерт",
    )
    window_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="Размер временного окна (сек)",
    )
    cooldown_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=3600,
        comment="Минимальный интервал между повторными алертами",
    )
    actual_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="Фактическое число упоминаний в окне",
    )
    fired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped["Project"] = relationship(back_populates="alerts")

    __table_args__ = (
        Index("ix_alert_project_fired", "project_id", "fired_at"),
        Index("ix_alert_status", "status"),
    )


class AlertRule(TimestampMixin, Base):
    """Правило генерации spike-алертов для бренда."""

    __tablename__ = "alert_rules"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    brand_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("brands.id", ondelete="CASCADE"),
        nullable=False,
    )
    threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    window_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=3600)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=3600)
    sentiment_filter: Mapped[Sentiment | None] = mapped_column(
        # values_callable гарантирует хранение .value (строчные буквы) вместо .name (заглавные)
        Enum(Sentiment, name="sentiment_enum", create_type=False, values_callable=lambda obj: [e.value for e in obj]),
        comment="Если задан — считать только упоминания с этой тональностью",
    )
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_fired_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        comment="Для расчёта cooldown",
    )
