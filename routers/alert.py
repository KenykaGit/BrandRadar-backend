import json
import uuid
from typing import Sequence

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from core.dependencies import get_current_user
from models.alerts import AlertStatus
from models.events import EventLevel
from models.users import User
from schemas import AlertRead
from services import AlertService
from services.alert_bus import subscribe
from services.event_logger import log_alert_event

# Роутер алертов
router = APIRouter(prefix="/alerts", tags=["Алерты"])


def get_alert_service(
    session: AsyncSession = Depends(db.get_session),
) -> AlertService:
    """Фабрика сервиса алертов."""
    return AlertService(session)


@router.get("/stream", summary="SSE-поток новых алертов")
async def alert_stream(
    current_user: User = Depends(get_current_user),
):
    """Server-Sent Events: присылает алерт в реальном времени при срабатывании spike-правила."""

    async def event_generator():
        async for alert in subscribe():
            yield f"data: {json.dumps(alert)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.get("/{alert_id}", response_model=AlertRead)
async def get_alert(
    alert_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: AlertService = Depends(get_alert_service),
):
    """Получить алерт по ID."""
    alert = await service.get(alert_id)
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Алерт не найден"})
    return alert


@router.post("/{alert_id}/acknowledge", response_model=AlertRead)
async def acknowledge_alert(
    alert_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: AlertService = Depends(get_alert_service),
):
    """Подтвердить (заметить) алерт."""
    alert = await service.acknowledge(alert_id)
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Алерт не найден"})

    # Логируем подтверждение алерта — категория Alert
    await log_alert_event(
        session,
        level=EventLevel.INFO,
        message=f"Алерт подтверждён: {alert.title}",
        project_id=alert.project_id,
        user=current_user.email,
        details=f"Алерт {alert_id} переведён в статус acknowledged",
        extra={"alert_id": str(alert_id)},
    )

    return alert


@router.post("/{alert_id}/resolve", response_model=AlertRead)
async def resolve_alert(
    alert_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: AlertService = Depends(get_alert_service),
):
    """Разрешить (закрыть) алерт."""
    alert = await service.resolve(alert_id)
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Алерт не найден"})

    # Логируем разрешение алерта — категория Alert
    await log_alert_event(
        session,
        level=EventLevel.INFO,
        message=f"Алерт разрешён: {alert.title}",
        project_id=alert.project_id,
        user=current_user.email,
        details=f"Алерт {alert_id} переведён в статус resolved",
        extra={"alert_id": str(alert_id)},
    )

    return alert


@router.delete("/{alert_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_alert(
    alert_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: AlertService = Depends(get_alert_service),
):
    """Удалить алерт."""
    # Сервис не предоставляет метод удаления алертов напрямую
    # Переделали на delete, но это может быть не реализовано
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED, detail={"message": "Удаление алертов не поддерживается"}
    )


# Вложенный роутер для алертов проекта
project_alerts_router = APIRouter(prefix="/projects/{project_id}/alerts", tags=["Алерты"])


@project_alerts_router.get("/", response_model=Sequence[AlertRead])
async def list_project_alerts(
    project_id: uuid.UUID,
    show_resolved: bool = False,
    offset: int = 0,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    service: AlertService = Depends(get_alert_service),
):
    """
    Получить список алертов проекта.

    Параметры:
    - show_resolved: Показывать решенные алерты
    - offset: Начальная позиция
    - limit: Максимальное количество результатов
    """
    return await service.list_by_project(project_id, show_resolved=show_resolved, offset=offset, limit=limit)
