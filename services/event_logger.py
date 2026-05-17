"""Вспомогательный модуль для fire-and-forget логирования бизнес-событий.

Все публичные функции оборачивают запись события в try/except —
ошибка логирования никогда не прерывает основную бизнес-логику.

Компоненты соответствуют типам журнала в UI:
    alerting    → alert
    ml_pipeline → ml
    system      → system
    api         → settings
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from models.events import EventLevel
from repositories.event import EventRepository

logger = logging.getLogger(__name__)

# Имя пользователя-системы, когда действие инициировано автоматически
_SYSTEM_USER = "System"


async def log_alert_event(
    session: AsyncSession,
    *,
    level: EventLevel,
    message: str,
    project_id: uuid.UUID | None = None,
    user: str = _SYSTEM_USER,
    details: str | None = None,
    extra: dict | None = None,
) -> None:
    """Записать событие категории Alert (component=alerting)."""
    await _write(
        session,
        component="alerting",
        level=level,
        message=message,
        project_id=project_id,
        user=user,
        details=details or message,
        extra=extra,
    )


async def log_ml_event(
    session: AsyncSession,
    *,
    level: EventLevel,
    message: str,
    project_id: uuid.UUID | None = None,
    user: str = _SYSTEM_USER,
    details: str | None = None,
    extra: dict | None = None,
) -> None:
    """Записать событие категории ML (component=ml_pipeline)."""
    await _write(
        session,
        component="ml_pipeline",
        level=level,
        message=message,
        project_id=project_id,
        user=user,
        details=details or message,
        extra=extra,
    )


async def log_system_event(
    session: AsyncSession,
    *,
    level: EventLevel,
    message: str,
    project_id: uuid.UUID | None = None,
    user: str = _SYSTEM_USER,
    details: str | None = None,
    extra: dict | None = None,
) -> None:
    """Записать событие категории System (component=system)."""
    await _write(
        session,
        component="system",
        level=level,
        message=message,
        project_id=project_id,
        user=user,
        details=details or message,
        extra=extra,
    )


async def log_settings_event(
    session: AsyncSession,
    *,
    level: EventLevel,
    message: str,
    project_id: uuid.UUID | None = None,
    user: str = _SYSTEM_USER,
    details: str | None = None,
    extra: dict | None = None,
) -> None:
    """Записать событие категории Settings (component=api)."""
    await _write(
        session,
        component="api",
        level=level,
        message=message,
        project_id=project_id,
        user=user,
        details=details or message,
        extra=extra,
    )


async def _write(
    session: AsyncSession,
    *,
    component: str,
    level: EventLevel,
    message: str,
    project_id: uuid.UUID | None,
    user: str,
    details: str,
    extra: dict | None,
) -> None:
    """Внутренняя функция записи события.

    Оборачивает вызов в try/except — ошибка записи события никогда
    не должна прерывать основную операцию.
    """
    try:
        payload: dict = {"user": user, "details": details}
        if extra:
            payload.update(extra)
        repo = EventRepository(session)
        await repo.log(
            level=level,
            component=component,
            message=message,
            project_id=project_id,
            payload=payload,
        )
    except Exception:
        logger.exception(
            "Не удалось записать событие [%s/%s]: %s",
            component,
            level.value,
            message,
        )
