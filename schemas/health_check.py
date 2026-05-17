from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from models.health_checks import HealthStatus


class HealthCheckBase(BaseModel):
    component: str = Field(max_length=128)
    status: HealthStatus
    details: dict | None = None


class HealthCheckCreate(HealthCheckBase):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}


class HealthCheckUpdate(BaseModel):
    status: HealthStatus | None = None
    details: dict | None = None

    model_config = {"extra": "forbid"}


class HealthCheckRead(HealthCheckBase):
    id: uuid.UUID
    checked_at: datetime

    model_config = {"from_attributes": True}


class SystemStatusResponse(BaseModel):
    """Общий статус здоровья системы."""
    healthy: bool


class CollectorStatusItem(BaseModel):
    """Статус одного коллектора (источника данных)."""
    name: str
    source_type: str
    status: str
    last_fetched_at: datetime | None
    error_message: str | None


class HealthTrendPoint(BaseModel):
    """Точка тренда health score бренда по одному дню."""
    date: str
    score: int


class BrandReputationData(BaseModel):
    """Репутационные метрики бренда: распределение тональности + кризисные инциденты."""
    positive_pct: int
    neutral_pct: int
    negative_pct: int
    crisis_incidents: int


class BrandHealthResponse(BaseModel):
    """Здоровье бренда: health score, тренд, репутация."""
    brand_id: str
    days: int
    health_score: int
    health_trend: list[HealthTrendPoint]
    reputation: BrandReputationData


class SystemHealthStatsResponse(BaseModel):
    """Системные метрики работоспособности сервиса."""
    processed_per_hour: int
    error_count_1h: int
    db_record_count: int


class ProjectComponentStatus(BaseModel):
    """Статус одного компонента проекта."""
    name: str
    status: str
    details: dict | None
    checked_at: datetime


class ProjectHealthResponse(BaseModel):
    """Статус здоровья проекта и всех его компонентов."""
    project_id: str
    healthy: bool
    components: list[ProjectComponentStatus]
