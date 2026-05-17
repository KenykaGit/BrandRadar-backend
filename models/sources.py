from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database import Base, TimestampMixin

if TYPE_CHECKING:
    from . import Mention, Project


class SourceType(str, enum.Enum):
    TELEGRAM = "telegram"
    RSS = "rss"
    WEB = "web"


class CollectorStatus(str, enum.Enum):
    IDLE = "idle"
    RUNNING = "running"
    ERROR = "error"
    DISABLED = "disabled"


class Source(TimestampMixin, Base):
    """Источник данных, привязанный к проекту."""

    __tablename__ = "sources"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_type: Mapped[SourceType] = mapped_column(
        # values_callable гарантирует хранение .value (строчные буквы) вместо .name (заглавные)
        Enum(SourceType, name="source_type_enum", values_callable=lambda obj: [e.value for e in obj]),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    config: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}", default=dict)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    collector_status: Mapped[CollectorStatus] = mapped_column(
        # values_callable гарантирует хранение .value (строчные буквы) вместо .name (заглавные)
        Enum(CollectorStatus, name="collector_status_enum", values_callable=lambda obj: [e.value for e in obj]),
        default=CollectorStatus.IDLE,
        nullable=False,
    )
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(Text)

    project: Mapped["Project"] = relationship(back_populates="sources")
    mentions: Mapped[list["Mention"]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "source_type",
            "name",
            name="uq_source_project_type_name",
        ),
    )
