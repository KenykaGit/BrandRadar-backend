"""Аналитика по упоминаниям бренда."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import Integer, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from core.dependencies import get_current_user
from infrastructure.cache import ANALYTICS_CACHE_TTL_SECONDS, cache
from models.alerts import Alert, AlertStatus
from models.mentions import Mention, Sentiment
from models.sources import Source
from models.users import User
from repositories.mention import MentionRepository
from schemas.analytics import (
    BusinessMetricsResponse,
    MetricValue,
    RiskBreakdownItem,
    SourceBreakdownItem,
    SummaryResponse,
    TimelineItem,
    SentimentBreakdownResponse,
)

router = APIRouter(prefix="/projects/{project_id}/analytics", tags=["Аналитика"])


@router.get("/summary", response_model=SummaryResponse)
async def get_summary(
    project_id: uuid.UUID,
    brand_id: uuid.UUID,
    days: int = 30,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
):
    """Сводная статистика: всего упоминаний, по релевантности и тональности.

    Выполняет 2 запроса к БД вместо 8: один агрегирующий по mentions
    (CASE/WHEN) + один по alerts. Параллельные запросы через asyncio.gather.
    Результат кэшируется в Redis на ANALYTICS_CACHE_TTL_SECONDS секунд.
    """
    cache_key = f"analytics:summary:{brand_id}:{project_id}:{days}"
    cached = await cache.get(cache_key)
    if cached is not None:
        return cached

    since = datetime.now(timezone.utc) - timedelta(days=days)

    # Один запрос считает все метрики по mentions через CASE-выражения
    mentions_stmt = select(
        func.count(Mention.id).label("total"),
        func.sum(case((Mention.relevance_label == "relevant", 1), else_=0)).label("relevant"),
        func.sum(case((Mention.relevance_label == "uncertain", 1), else_=0)).label("uncertain"),
        func.sum(case((Mention.relevance_label == "irrelevant", 1), else_=0)).label("irrelevant"),
        func.sum(case((Mention.sentiment_label == Sentiment.POSITIVE, 1), else_=0)).label("positive"),
        func.sum(case((Mention.sentiment_label == Sentiment.NEUTRAL, 1), else_=0)).label("neutral"),
        func.sum(case((Mention.sentiment_label == Sentiment.NEGATIVE, 1), else_=0)).label("negative"),
    ).where(
        Mention.brand_id == brand_id,
        Mention.published_at >= since,
        Mention.is_duplicate.is_(False),
    )

    # Параллельный запрос по активным алертам и агрегации mentions.
    # asyncio.gather не даёт выигрыша в рамках одного соединения (SQLAlchemy async
    # выполняет запросы последовательно на одной сессии), поэтому используем
    # отдельную сессию для алертов — это позволяет двум запросам идти параллельно.
    alerts_stmt = select(func.count(Alert.id)).where(
        Alert.project_id == project_id,
        Alert.status == AlertStatus.FIRED,
    )

    async def _fetch_active_alerts() -> int:
        async with db.async_session_maker() as s:
            return (await s.execute(alerts_stmt)).scalar_one()

    mentions_result, active_alerts = await asyncio.gather(
        session.execute(mentions_stmt),
        _fetch_active_alerts(),
    )

    row = mentions_result.one()

    result = {
        "brand_id": str(brand_id),
        "days": days,
        "total": row.total or 0,
        "by_relevance": {
            "relevant": int(row.relevant or 0),
            "uncertain": int(row.uncertain or 0),
            "irrelevant": int(row.irrelevant or 0),
        },
        "by_sentiment": {
            Sentiment.POSITIVE.value: int(row.positive or 0),
            Sentiment.NEUTRAL.value: int(row.neutral or 0),
            Sentiment.NEGATIVE.value: int(row.negative or 0),
        },
        "active_alerts": active_alerts,
    }

    await cache.set(cache_key, result)
    return result


@router.get("/timeline", response_model=list[TimelineItem])
async def get_timeline(
    project_id: uuid.UUID,
    brand_id: uuid.UUID,
    days: int = 30,
    granularity: str = "day",
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
):
    """Количество упоминаний по дням/часам с разбивкой по тональности.

    granularity="hour" — группировка по часам (для периода «сегодня»).
    granularity="day"  — группировка по дням (по умолчанию).
    """
    cache_key = f"analytics:timeline:{brand_id}:{days}:{granularity}"
    cached = await cache.get(cache_key)
    if cached is not None:
        return cached

    since = datetime.now(timezone.utc) - timedelta(days=days)
    trunc_unit = "hour" if granularity == "hour" else "day"

    stmt = (
        select(
            func.date_trunc(trunc_unit, Mention.published_at).label("day"),
            func.count(Mention.id).label("total"),
            func.sum(
                func.cast(Mention.sentiment_label == Sentiment.POSITIVE, type_=Integer())
            ).label("positive"),
            func.sum(
                func.cast(Mention.sentiment_label == Sentiment.NEUTRAL, type_=Integer())
            ).label("neutral"),
            func.sum(
                func.cast(Mention.sentiment_label == Sentiment.NEGATIVE, type_=Integer())
            ).label("negative"),
        )
        .where(
            Mention.brand_id == brand_id,
            Mention.published_at >= since,
            Mention.is_duplicate.is_(False),
        )
        .group_by("day")
        .order_by("day")
    )

    result = await session.execute(stmt)
    rows = result.fetchall()

    if trunc_unit == "hour":
        date_serializer = lambda row: row.day.isoformat()
    else:
        date_serializer = lambda row: row.day.date().isoformat()

    data = [
        {
            "date": date_serializer(row),
            "total": row.total,
            "positive": int(row.positive or 0),
            "neutral": int(row.neutral or 0),
            "negative": int(row.negative or 0),
        }
        for row in rows
    ]

    await cache.set(cache_key, data)
    return data


@router.get("/sentiment", response_model=SentimentBreakdownResponse)
async def get_sentiment_breakdown(
    project_id: uuid.UUID,
    brand_id: uuid.UUID,
    days: int = 30,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
):
    """Распределение тональности среди релевантных и uncertain упоминаний."""
    cache_key = f"analytics:sentiment:{brand_id}:{days}"
    cached = await cache.get(cache_key)
    if cached is not None:
        return cached

    since = datetime.now(timezone.utc) - timedelta(days=days)

    stmt = (
        select(
            Mention.sentiment_label,
            func.count(Mention.id).label("count"),
        )
        .where(
            Mention.brand_id == brand_id,
            Mention.published_at >= since,
            Mention.is_duplicate.is_(False),
            Mention.relevance_label.in_(["relevant", "uncertain"]),
            Mention.sentiment_label.is_not(None),
        )
        .group_by(Mention.sentiment_label)
    )

    result = await session.execute(stmt)
    rows = result.fetchall()

    data = {row.sentiment_label.value: row.count for row in rows}
    total = sum(data.values())

    response = {
        "brand_id": str(brand_id),
        "days": days,
        "total": total,
        "distribution": data,
        "percentages": {k: round(v / total * 100, 1) if total else 0 for k, v in data.items()},
    }

    await cache.set(cache_key, response)
    return response


@router.get("/sources", response_model=list[SourceBreakdownItem])
async def get_sources_breakdown(
    project_id: uuid.UUID,
    brand_id: uuid.UUID,
    days: int = 30,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
):
    """Разбивка упоминаний по типу источника."""
    cache_key = f"analytics:sources:{brand_id}:{days}"
    cached = await cache.get(cache_key)
    if cached is not None:
        return cached

    since = datetime.now(timezone.utc) - timedelta(days=days)

    _label_map = {"telegram": "Telegram", "rss": "RSS/СМИ", "web": "Веб"}

    stmt = (
        select(
            Source.source_type,
            func.count(Mention.id).label("mentions"),
        )
        .join(Source, Mention.source_id == Source.id)
        .where(
            Mention.brand_id == brand_id,
            Mention.published_at >= since,
            Mention.is_duplicate.is_(False),
        )
        .group_by(Source.source_type)
        .order_by(func.count(Mention.id).desc())
    )

    result = await session.execute(stmt)
    rows = result.fetchall()

    data = [
        {
            "source": _label_map.get(row.source_type.value, row.source_type.value),
            "mentions": row.mentions,
        }
        for row in rows
    ]

    await cache.set(cache_key, data)
    return data


@router.get("/risk", response_model=list[RiskBreakdownItem])
async def get_risk_breakdown(
    project_id: uuid.UUID,
    brand_id: uuid.UUID,
    days: int = 30,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
):
    """Распределение упоминаний по уровню риска (вычисляется из релевантности + тональности)."""
    cache_key = f"analytics:risk:{brand_id}:{days}"
    cached = await cache.get(cache_key)
    if cached is not None:
        return cached

    # Порог релевантности, выше которого негативное упоминание считается высоким риском
    HIGH_RISK_RELEVANCE_THRESHOLD = 0.8

    since = datetime.now(timezone.utc) - timedelta(days=days)

    risk_expr = case(
        (
            # High risk: негативное + релевантное + очень высокая релевантность (>0.8)
            (Mention.relevance_label == "relevant")
            & (Mention.sentiment_label == Sentiment.NEGATIVE)
            & (Mention.relevance_score > HIGH_RISK_RELEVANCE_THRESHOLD),
            "high",
        ),
        (
            # Medium risk: негативное + uncertain, либо негативное + relevant но score <= 0.8
            (Mention.sentiment_label == Sentiment.NEGATIVE)
            & Mention.relevance_label.in_(["relevant", "uncertain"]),
            "medium",
        ),
        (
            Mention.relevance_label.in_(["relevant", "uncertain"])
            & Mention.sentiment_label.in_([Sentiment.POSITIVE, Sentiment.NEUTRAL]),
            "low",
        ),
        else_="none",
    )

    stmt = (
        select(risk_expr.label("level"), func.count(Mention.id).label("count"))
        .where(
            Mention.brand_id == brand_id,
            Mention.published_at >= since,
            Mention.is_duplicate.is_(False),
        )
        .group_by("level")
    )

    result = await session.execute(stmt)
    rows = result.fetchall()

    counts = {row.level: row.count for row in rows}
    order = ["high", "medium", "low", "none"]

    data = [{"level": lvl, "count": counts.get(lvl, 0)} for lvl in order]

    await cache.set(cache_key, data)
    return data


def _compute_nps(positive: int, negative: int, total: int) -> float:
    """Вычисляет Net Promoter Score по формуле NPS = %positive - %negative.

    Возвращает 0.0, если upоминаний нет (деление на ноль).
    Диапазон результата: -100.0..+100.0.
    """
    if total == 0:
        return 0.0
    return round((positive / total - negative / total) * 100, 2)


def _compute_positive_to_negative_ratio(positive: int, negative: int) -> float:
    """Вычисляет соотношение позитивных к негативным упоминаниям.

    Знаменатель — max(negative, 1) для защиты от деления на ноль.
    """
    return round(positive / max(negative, 1), 2)


def _compute_neutral_share_percent(neutral: int, total: int) -> float:
    """Вычисляет долю нейтральных упоминаний в процентах.

    Возвращает 0.0 при отсутствии упоминаний.
    """
    if total == 0:
        return 0.0
    return round((neutral / total) * 100, 2)


def _compute_engagement_score(positive: int, negative: int, total: int) -> float:
    """Вычисляет вовлечённость аудитории как % "небезразличных" упоминаний.

    Небезразличные — все, кроме нейтральных (positive + negative).
    Знаменатель — max(total, 1) для безопасности.
    """
    return round(((positive + negative) / max(total, 1)) * 100, 2)


def _build_metric_value(current_val: float, previous_val: float) -> MetricValue:
    """Собирает MetricValue с вычисленным трендом."""
    return MetricValue(
        current=current_val,
        previous=previous_val,
        trend=round(current_val - previous_val, 2),
    )


@router.get("/brands/{brand_id}/business-metrics", response_model=BusinessMetricsResponse)
async def get_business_metrics(
    project_id: uuid.UUID,
    brand_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
) -> BusinessMetricsResponse:
    """Бизнес-метрики бренда с трендом: текущие 7 дней vs предыдущие 7 дней.

    Возвращает пять метрик:
    - nps: Net Promoter Score (-100..+100)
    - positive_to_negative_ratio: соотношение позитива к негативу
    - neutral_share_percent: доля нейтральных упоминаний (%)
    - engagement_score: % "небезразличных" упоминаний
    - crisis_incidents_count: кол-во кризисных инцидентов (NEGATIVE + relevant + score >= 0.7)

    Оба периода запрашиваются параллельно через asyncio.gather с отдельными сессиями,
    что вдвое сокращает время ответа при латентности БД.
    """
    now = datetime.now(timezone.utc)
    current_since = now - timedelta(days=7)
    previous_since = now - timedelta(days=14)
    previous_until = current_since

    # Параллельный запрос двух периодов — каждый в отдельной сессии.
    # Это позволяет двум SQL-запросам выполняться одновременно через пул соединений,
    # вместо последовательного выполнения current → previous.
    async def _fetch_current() -> dict:
        async with db.async_session_maker() as s:
            return await MentionRepository(s).get_business_metrics(
                brand_id, since=current_since, until=now
            )

    async def _fetch_previous() -> dict:
        async with db.async_session_maker() as s:
            return await MentionRepository(s).get_business_metrics(
                brand_id, since=previous_since, until=previous_until
            )

    current_data, previous_data = await asyncio.gather(
        _fetch_current(),
        _fetch_previous(),
    )

    # Текущий период
    cur_total = current_data["total"]
    cur_pos = current_data["positive"]
    cur_neu = current_data["neutral"]
    cur_neg = current_data["negative"]
    cur_crisis = current_data["crisis"]

    # Предыдущий период
    prev_total = previous_data["total"]
    prev_pos = previous_data["positive"]
    prev_neu = previous_data["neutral"]
    prev_neg = previous_data["negative"]
    prev_crisis = previous_data["crisis"]

    return BusinessMetricsResponse(
        nps=_build_metric_value(
            _compute_nps(cur_pos, cur_neg, cur_total),
            _compute_nps(prev_pos, prev_neg, prev_total),
        ),
        positive_to_negative_ratio=_build_metric_value(
            _compute_positive_to_negative_ratio(cur_pos, cur_neg),
            _compute_positive_to_negative_ratio(prev_pos, prev_neg),
        ),
        neutral_share_percent=_build_metric_value(
            _compute_neutral_share_percent(cur_neu, cur_total),
            _compute_neutral_share_percent(prev_neu, prev_total),
        ),
        engagement_score=_build_metric_value(
            _compute_engagement_score(cur_pos, cur_neg, cur_total),
            _compute_engagement_score(prev_pos, prev_neg, prev_total),
        ),
        crisis_incidents_count=_build_metric_value(
            float(cur_crisis),
            float(prev_crisis),
        ),
    )
