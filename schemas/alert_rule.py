from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from models.alerts import Sentiment


class AlertRuleBase(BaseModel):
    brand_id: uuid.UUID
    threshold: int
    window_seconds: int = 3600
    cooldown_seconds: int = 3600
    sentiment_filter: Sentiment | None = None
    is_enabled: bool = True


class AlertRuleCreate(AlertRuleBase):
    model_config = {"extra": "forbid"}


class AlertRuleUpdate(BaseModel):
    threshold: int | None = None
    window_seconds: int | None = None
    cooldown_seconds: int | None = None
    sentiment_filter: Sentiment | None = None
    is_enabled: bool | None = None

    model_config = {"extra": "forbid"}


class AlertRuleRead(AlertRuleBase):
    id: uuid.UUID
    last_fired_at: datetime | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
