import uuid
from datetime import datetime, timedelta, timezone
from typing import Sequence

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import Integer, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from core.dependencies import get_current_user
from models.alerts import Alert
from models.events import Event, EventLevel
from models.mentions import Mention, Sentiment
from models.sources import Source
from models.users import User
from schemas import HealthCheckRead
from schemas.health_check import (
    BrandHealthResponse,
    BrandReputationData,
    CollectorStatusItem,
    HealthTrendPoint,
    ProjectComponentStatus,
    ProjectHealthResponse,
    SystemHealthStatsResponse,
    SystemStatusResponse,
)
from services import HealthCheckService

# Роутер проверок здоровья системы
health_router = APIRouter(prefix="/health", tags=["Здоровье системы"])
project_health_router = APIRouter(prefix="/projects/{project_id}/health", tags=["Здоровье системы"])


def get_health_check_service(
    session: AsyncSession = Depends(db.get_session),
) -> HealthCheckService:
    """Фабрика сервиса проверок здоровья."""
    return HealthCheckService(session)


@health_router.get("", response_model=Sequence[HealthCheckRead])
async def get_system_health(
    service: HealthCheckService = Depends(get_health_check_service),
):
    """
    Получить статус здоровья всех компонентов системы.

    Этот эндпоинт доступен без аутентификации для целей мониторинга.
    """
    return await service.get_all_statuses()


@health_router.get("/status", response_model=SystemStatusResponse)
async def get_system_status(
    service: HealthCheckService = Depends(get_health_check_service),
):
    """
    Получить общий статус здоровья системы (boolean).

    Возвращает: {"healthy": true/false}
    Этот эндпоинт доступен без аутентификации для целей мониторинга.
    """
    is_healthy = await service.is_system_healthy()
    return SystemStatusResponse(healthy=is_healthy)


@health_router.get("/component/{component_name}", response_model=HealthCheckRead)
async def get_component_health(
    component_name: str,
    service: HealthCheckService = Depends(get_health_check_service),
):
    """Получить статус конкретного компонента системы."""
    health_check = await service.get_by_component(component_name)
    if health_check is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"message": f"Компонент '{component_name}' не найден"}
        )
    return health_check


@health_router.get("/collectors", response_model=list[CollectorStatusItem])
async def get_collectors_status(
    session: AsyncSession = Depends(db.get_session),
):
    """Статус каждого коллектора (Web, RSS, Telegram)."""
    from models.projects import Project
    from services.seed import SYSTEM_PROJECT_ID

    # Используем scalars().first() вместо scalar_one_or_none(), т.к. ORM-джоины
    # по eager-loaded коллекциям (brands, sources и т.д.) могут порождать
    # несколько строк в результирующем наборе, даже при уникальном PK
    result = await session.execute(
        select(Project).where(Project.id == SYSTEM_PROJECT_ID).limit(1)
    )
    project = result.scalars().first()
    if project is None:
        return []

    result = await session.execute(select(Source).where(Source.project_id == project.id))
    sources = result.scalars().all()

    return [
        {
            "name": s.name,
            "source_type": s.source_type,
            "status": s.collector_status,
            "last_fetched_at": s.last_fetched_at,
            "error_message": s.error_message,
        }
        for s in sources
    ]


@project_health_router.get("/brand", response_model=BrandHealthResponse)
async def get_brand_health(
    project_id: uuid.UUID,
    brand_id: uuid.UUID,
    days: int = 30,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
):
    """Здоровье бренда: health score, тренд, reputation, кризисные инциденты."""
    since = datetime.now(timezone.utc) - timedelta(days=days)

    # Sentiment distribution за период
    sent_stmt = (
        select(Mention.sentiment_label, func.count(Mention.id).label("cnt"))
        .where(
            Mention.brand_id == brand_id,
            Mention.published_at >= since,
            Mention.is_duplicate.is_(False),
            Mention.relevance_label.in_(["relevant", "uncertain"]),
            Mention.sentiment_label.is_not(None),
        )
        .group_by(Mention.sentiment_label)
    )
    sent_rows = (await session.execute(sent_stmt)).fetchall()
    counts = {row.sentiment_label.value: row.cnt for row in sent_rows}
    total_sent = sum(counts.values())
    pos_pct = round(counts.get("positive", 0) / total_sent * 100) if total_sent else 0
    neu_pct = round(counts.get("neutral", 0) / total_sent * 100) if total_sent else 0
    neg_pct = round(counts.get("negative", 0) / total_sent * 100) if total_sent else 0

    # Health score: 50 + (pos - neg) * 0.5, клампировано [0..100]
    health_score = max(0, min(100, round(50 + (pos_pct - neg_pct) * 0.5)))

    # Тренд: health score по дням за последние 14 дней
    trend_since = datetime.now(timezone.utc) - timedelta(days=14)
    trend_stmt = (
        select(
            func.date_trunc("day", Mention.published_at).label("day"),
            func.sum(func.cast(Mention.sentiment_label == Sentiment.POSITIVE, Integer)).label("pos"),
            func.sum(func.cast(Mention.sentiment_label == Sentiment.NEGATIVE, Integer)).label("neg"),
            func.count(Mention.id).label("total"),
        )
        .where(
            Mention.brand_id == brand_id,
            Mention.published_at >= trend_since,
            Mention.is_duplicate.is_(False),
            Mention.relevance_label.in_(["relevant", "uncertain"]),
            Mention.sentiment_label.is_not(None),
        )
        .group_by("day")
        .order_by("day")
    )
    trend_rows = (await session.execute(trend_stmt)).fetchall()
    trend = []
    for row in trend_rows:
        t = row.total or 0
        p = int(row.pos or 0)
        n = int(row.neg or 0)
        p_pct = round(p / t * 100) if t else 0
        n_pct = round(n / t * 100) if t else 0
        score = max(0, min(100, round(50 + (p_pct - n_pct) * 0.5)))
        trend.append({"date": row.day.date().isoformat(), "score": score})

    # Кризисные инциденты: алерты со статусом FIRED за период
    crisis_count = (
        await session.execute(
            select(func.count(Alert.id)).where(
                Alert.project_id == project_id,
                Alert.fired_at >= since,
            )
        )
    ).scalar_one()

    return BrandHealthResponse(
        brand_id=str(brand_id),
        days=days,
        health_score=health_score,
        health_trend=[HealthTrendPoint(**point) for point in trend],
        reputation=BrandReputationData(
            positive_pct=pos_pct,
            neutral_pct=neu_pct,
            negative_pct=neg_pct,
            crisis_incidents=crisis_count,
        ),
    )


@project_health_router.get("/system", response_model=SystemHealthStatsResponse)
async def get_system_health_stats(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
):
    """Системные метрики: скорость обработки, ошибки, размер БД."""
    now = datetime.now(timezone.utc)
    one_hour_ago = now - timedelta(hours=1)

    # Обработано за последний час
    processed_per_hour = (
        await session.execute(
            select(func.count(Mention.id)).where(Mention.created_at >= one_hour_ago)
        )
    ).scalar_one()

    # Ошибки за последний час (events с level=error/critical)
    error_count = (
        await session.execute(
            select(func.count(Event.id)).where(
                Event.created_at >= one_hour_ago,
                Event.level.in_([EventLevel.ERROR, EventLevel.CRITICAL]),
            )
        )
    ).scalar_one()

    # Всего записей в mentions
    db_record_count = (
        await session.execute(select(func.count(Mention.id)))
    ).scalar_one()

    return {
        "processed_per_hour": processed_per_hour,
        "error_count_1h": error_count,
        "db_record_count": db_record_count,
    }


# Роутер для health проекта (если нужно)
@project_health_router.get("", response_model=ProjectHealthResponse)
async def get_project_health(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: HealthCheckService = Depends(get_health_check_service),
):
    """
    Получить статус здоровья всех компонентов, релевантных проекту.

    Включает информацию о состоянии источников данных и других сервисов.
    """
    statuses = await service.get_all_statuses()
    is_healthy = await service.is_system_healthy()

    return ProjectHealthResponse(
        project_id=str(project_id),
        healthy=is_healthy,
        components=[
            ProjectComponentStatus(
                name=s.component,
                status=s.status,
                details=s.details,
                checked_at=s.checked_at,
            )
            for s in statuses
        ],
    )
