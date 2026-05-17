from __future__ import annotations

import enum
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Enum, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database import Base, TimestampMixin

if TYPE_CHECKING:
    from . import Project


class EventLevel(str, enum.Enum):
    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class Event(TimestampMixin, Base):
    """
    Журнал событий системы: сбор завершён, алерт сработал,
    источник упал и т.д.
    """

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    level: Mapped[EventLevel] = mapped_column(
        # values_callable гарантирует хранение .value (строчные буквы) вместо .name (заглавные)
        Enum(EventLevel, name="event_level_enum", values_callable=lambda obj: [e.value for e in obj]),
        nullable=False,
    )
    component: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="collector | ml_pipeline | dedup | alerting | api",
    )
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict | None] = mapped_column(JSONB)

    project: Mapped[Project | None] = relationship(back_populates="events")
    keywords: Mapped[list[EventKeyword]] = relationship(
        back_populates="event",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index("ix_event_project_created", "project_id", "created_at"),
        Index("ix_event_level", "level"),
    )


class EventKeyword(Base):
    """Ключевые слова (теги) события. Уникальны в рамках одного события."""

    __tablename__ = "event_keywords"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("events.id", ondelete="CASCADE"),
        nullable=False,
    )
    keyword: Mapped[str] = mapped_column(String(128), nullable=False)

    event: Mapped[Event] = relationship(back_populates="keywords")

    __table_args__ = (
        UniqueConstraint("event_id", "keyword", name="uq_event_keywords_event_id_keyword"),
        Index("ix_event_keywords_event_id", "event_id"),
    )
