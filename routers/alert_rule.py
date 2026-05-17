import uuid
from typing import Sequence

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from core.dependencies import get_current_user
from models.events import EventLevel
from models.users import User
from schemas import AlertRuleCreate, AlertRuleRead, AlertRuleUpdate
from services import AlertRuleService
from services.event_logger import log_settings_event

# Роутер правил алертов
router = APIRouter(prefix="/alert-rules", tags=["Правила алертов"])


def get_alert_rule_service(
    session: AsyncSession = Depends(db.get_session),
) -> AlertRuleService:
    """Фабрика сервиса правил алертов."""
    return AlertRuleService(session)


@router.get("/{rule_id}", response_model=AlertRuleRead)
async def get_alert_rule(
    rule_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: AlertRuleService = Depends(get_alert_rule_service),
):
    """Получить правило алерта по ID."""
    rule = await service.get(rule_id)
    if rule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Правило алерта не найдено"})
    return rule


@router.put("/{rule_id}", response_model=AlertRuleRead)
async def update_alert_rule(
    rule_id: uuid.UUID,
    rule_data: AlertRuleUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: AlertRuleService = Depends(get_alert_rule_service),
):
    """Обновить правило алерта."""
    rule = await service.update(rule_id, rule_data)
    if rule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Правило алерта не найдено"})

    # Логируем обновление правила алерта — категория Settings
    await log_settings_event(
        session,
        level=EventLevel.INFO,
        message=f"Обновлено правило алерта: {rule_id}",
        user=current_user.email,
        details=f"Правило алерта {rule_id} обновлено",
        extra={
            "rule_id": str(rule_id),
            "threshold": rule.threshold,
            "window_seconds": rule.window_seconds,
            "is_enabled": rule.is_enabled,
        },
    )

    return rule


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_alert_rule(
    rule_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: AlertRuleService = Depends(get_alert_rule_service),
):
    """Удалить правило алерта."""
    result = await service.delete(rule_id)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Правило алерта не найдено"})

    # Логируем удаление правила алерта — категория Settings
    await log_settings_event(
        session,
        level=EventLevel.INFO,
        message=f"Удалено правило алерта: {rule_id}",
        user=current_user.email,
        details=f"Правило алерта {rule_id} удалено",
        extra={"rule_id": str(rule_id)},
    )


# Вложенный роутер для правил алертов проекта
project_alert_rules_router = APIRouter(prefix="/projects/{project_id}/alert-rules", tags=["Правила алертов"])


@project_alert_rules_router.get("/", response_model=Sequence[AlertRuleRead])
async def list_project_alert_rules(
    project_id: uuid.UUID,
    brand_id: uuid.UUID | None = None,
    enabled_only: bool = True,
    offset: int = 0,
    limit: int = 100,
    current_user: User = Depends(get_current_user),
    service: AlertRuleService = Depends(get_alert_rule_service),
):
    """
    Получить список правил алертов проекта.

    Параметры:
    - brand_id: ID бренда для фильтрации (требуется)
    - enabled_only: Только активные правила
    - offset: Начальная позиция
    - limit: Максимальное количество результатов
    """
    if brand_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "Параметр brand_id обязателен"})

    return await service.list_by_brand(brand_id, enabled_only=enabled_only)


@project_alert_rules_router.post("/", response_model=AlertRuleRead, status_code=status.HTTP_201_CREATED)
async def create_project_alert_rule(
    project_id: uuid.UUID,
    rule_data: AlertRuleCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: AlertRuleService = Depends(get_alert_rule_service),
):
    """Создать новое правило алерта для проекта."""
    rule = await service.create(rule_data)

    # Логируем создание правила алерта — категория Settings
    await log_settings_event(
        session,
        level=EventLevel.INFO,
        message=f"Создано правило алерта: {rule.id}",
        user=current_user.email,
        details=f"Правило алерта создано для бренда {rule_data.brand_id}",
        extra={
            "rule_id": str(rule.id),
            "brand_id": str(rule_data.brand_id),
            "threshold": rule.threshold,
            "window_seconds": rule.window_seconds,
        },
    )

    return rule
