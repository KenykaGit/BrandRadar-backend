import uuid
from datetime import datetime
from typing import Literal, Sequence

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from core.dependencies import get_current_user
from models.events import EventLevel
from models.users import User
from schemas import EventJournalRead, EventKeywordAdd, EventKeywordRead, EventRead
from services import EventService

# Роутер событий
router = APIRouter(prefix="/events", tags=["События"])


def get_event_service(
    session: AsyncSession = Depends(db.get_session),
) -> EventService:
    """Фабрика сервиса событий."""
    return EventService(session)


@router.get("/{event_id}", response_model=EventRead)
async def get_event(
    event_id: int,
    current_user: User = Depends(get_current_user),
    service: EventService = Depends(get_event_service),
):
    """Получить событие по ID."""
    event = await service.get(event_id)
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Событие не найдено"})
    return event


@router.post(
    "/{event_id}/keywords",
    response_model=EventKeywordRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_keyword(
    event_id: int,
    body: EventKeywordAdd,
    current_user: User = Depends(get_current_user),
    service: EventService = Depends(get_event_service),
):
    """Добавить ключевое слово к событию."""
    return await service.add_keyword(event_id, body.keyword)


@router.delete(
    "/{event_id}/keywords/{keyword}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_keyword(
    event_id: int,
    keyword: str,
    current_user: User = Depends(get_current_user),
    service: EventService = Depends(get_event_service),
):
    """Удалить ключевое слово события."""
    await service.remove_keyword(event_id, keyword)


@router.get("/{event_id}/keywords", response_model=list[EventKeywordRead])
async def list_keywords(
    event_id: int,
    current_user: User = Depends(get_current_user),
    service: EventService = Depends(get_event_service),
):
    """Получить список ключевых слов события."""
    return await service.list_keywords(event_id)


# Вложенный роутер для событий проекта
project_events_router = APIRouter(prefix="/projects/{project_id}/events", tags=["События"])


@project_events_router.get("/", response_model=Sequence[EventRead])
async def list_project_events(
    project_id: uuid.UUID,
    level: EventLevel | None = None,
    component: str | None = None,
    since: datetime | None = None,
    offset: int = 0,
    limit: int = 100,
    current_user: User = Depends(get_current_user),
    service: EventService = Depends(get_event_service),
):
    """
    Получить журнал событий проекта с поддержкой пагинации.

    Параметры:
    - level: Уровень события (info, warning, error, critical)
    - component: Компонент системы для фильтрации
    - since: События после указанного времени
    - offset: Начальная позиция для пагинации
    - limit: Максимальное количество результатов
    """
    return await service.list_by_project(
        project_id, level=level, component=component, since=since, offset=offset, limit=limit
    )


_TYPE_TO_COMPONENT: dict[str, list[str]] = {
    "alert": ["alerting"],
    "ml": ["ml_pipeline"],
    "settings": ["api"],
    "system": ["collector", "dedup"],
}


@project_events_router.get("/journal", response_model=list[EventJournalRead])
async def list_journal(
    project_id: uuid.UUID,
    type: Literal["alert", "settings", "system", "ml"] | None = None,
    since: datetime | None = None,
    offset: int = 0,
    limit: int = 100,
    current_user: User = Depends(get_current_user),
    service: EventService = Depends(get_event_service),
):
    """Журнал аудита в UI-формате: time / event / type / user / details."""
    components = _TYPE_TO_COMPONENT.get(type, []) if type is not None else None
    if components:
        # список событий по каждому компоненту объединяем через несколько запросов
        all_events = []
        for comp in components:
            events = await service.list_by_project(
                project_id, component=comp, since=since, offset=0, limit=limit
            )
            all_events.extend(events)
        # сортируем и обрезаем
        all_events.sort(key=lambda e: e.created_at, reverse=True)
        events_page = all_events[offset : offset + limit]
    else:
        events_page = await service.list_by_project(
            project_id, since=since, offset=offset, limit=limit
        )
    return [EventJournalRead.model_validate(e) for e in events_page]


# Роутер системных событий (глобальных)
system_events_router = APIRouter(prefix="/events/system", tags=["События"])


@system_events_router.get("/", response_model=Sequence[EventRead])
async def list_system_events(
    level: EventLevel | None = None,
    since: datetime | None = None,
    offset: int = 0,
    limit: int = 100,
    current_user: User = Depends(get_current_user),
    service: EventService = Depends(get_event_service),
):
    """
    Получить системные события (независимые от проекта) с поддержкой пагинации.

    Параметры:
    - level: Уровень события (info, warning, error, critical)
    - since: События после указанного времени
    - offset: Начальная позиция для пагинации
    - limit: Максимальное количество результатов
    """
    return await service.list_system_events(level=level, since=since, offset=offset, limit=limit)
