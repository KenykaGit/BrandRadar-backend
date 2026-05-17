from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class HealthStatus(str, enum.Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


class HealthCheck(Base):
    """
    Состояние компонента системы.
    Обновляется периодически каждым воркером / сервисом.
    """

    __tablename__ = "health_checks"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    component: Mapped[str] = mapped_column(
        String(128),
        unique=True,
        nullable=False,
        comment="collector | ml_pipeline | alerting | api",
    )
    status: Mapped[HealthStatus] = mapped_column(
        # values_callable гарантирует хранение .value (строчные буквы) вместо .name (заглавные)
        Enum(HealthStatus, name="health_status_enum", values_callable=lambda obj: [e.value for e in obj]),
        nullable=False,
    )
    details: Mapped[dict | None] = mapped_column(
        JSONB,
        comment="latency, queue_size, last_error и т.д.",
    )
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
