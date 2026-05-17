from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from models.alerts import AlertStatus


class AlertBase(BaseModel):
    project_id: uuid.UUID
    brand_id: uuid.UUID | None = None
    cluster_id: uuid.UUID | None = None
    title: str = Field(max_length=512)
    message: str | None = None
    threshold: int
    window_seconds: int
    cooldown_seconds: int = 3600
    actual_count: int


class AlertCreate(AlertBase):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}


class AlertUpdate(BaseModel):
    status: AlertStatus | None = None
    acknowledged_at: datetime | None = None
    resolved_at: datetime | None = None

    model_config = {"extra": "forbid"}


class AlertRead(AlertBase):
    id: uuid.UUID
    status: AlertStatus
    fired_at: datetime
    acknowledged_at: datetime | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
