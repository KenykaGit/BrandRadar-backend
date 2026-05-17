"""Pydantic-схемы для аналитических эндпоинтов."""

from __future__ import annotations

from pydantic import BaseModel


class MetricValue(BaseModel):
    """Значение одной бизнес-метрики с трендом.

    Содержит значение за текущий период (last 7 days),
    предыдущий период (7-14 days ago) и тренд (current - previous).
    """

    current: float
    previous: float
    trend: float


class BusinessMetricsResponse(BaseModel):
    """Ответ эндпоинта бизнес-метрик бренда.

    Собирает пять ключевых метрик с периодическим сравнением.
    """

    # Net Promoter Score: диапазон -100..+100
    nps: MetricValue
    # Соотношение позитивных к негативным упоминаниям
    positive_to_negative_ratio: MetricValue
    # Доля нейтральных упоминаний в процентах
    neutral_share_percent: MetricValue
    # Вовлечённость аудитории: % "небезразличных" упоминаний
    engagement_score: MetricValue
    # Количество кризисных инцидентов (NEGATIVE + relevant + score >= 0.7)
    crisis_incidents_count: MetricValue


class SentimentDistributionItem(BaseModel):
    """Элемент распределения тональности (label → count)."""
    label: str
    count: int


class SummaryResponse(BaseModel):
    """Ответ эндпоинта /summary."""
    brand_id: str
    days: int
    total: int
    by_relevance: dict[str, int]
    by_sentiment: dict[str, int]
    active_alerts: int


class TimelineItem(BaseModel):
    """Элемент временного ряда упоминаний по дням."""
    date: str
    total: int
    positive: int
    neutral: int
    negative: int


class SentimentBreakdownResponse(BaseModel):
    """Ответ эндпоинта /sentiment."""
    brand_id: str
    days: int
    total: int
    distribution: dict[str, int]
    percentages: dict[str, float]


class SourceBreakdownItem(BaseModel):
    """Элемент разбивки упоминаний по источнику."""
    source: str
    mentions: int


class RiskBreakdownItem(BaseModel):
    """Элемент разбивки упоминаний по уровню риска."""
    level: str
    count: int
