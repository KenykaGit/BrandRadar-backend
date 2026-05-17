from __future__ import annotations

import uuid
from datetime import datetime
from typing import Sequence

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from models import Event
from models.events import EventKeyword, EventLevel
from repositories import EventRepository, ProjectRepository
from schemas import EventCreate


class EventService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = EventRepository(session)
        self._projects = ProjectRepository(session)

    async def _require_project(self, project_id: uuid.UUID) -> None:
        if await self._projects.get_by_id(project_id) is None:
            raise HTTPException(404, detail={"message": "Проект не найден"})

    async def _require_event(self, event_id: int) -> Event:
        """Вернуть событие или поднять 404."""
        event = await self.repo.get_by_id(event_id)
        if event is None:
            raise HTTPException(404, detail={"message": "Событие не найдено"})
        return event

    async def log(self, data: EventCreate) -> Event:
        if data.project_id is not None:
            await self._require_project(data.project_id)
        return await self.repo.log(
            level=data.level,
            component=data.component,
            message=data.message,
            project_id=data.project_id,
            payload=data.payload,
        )

    async def get(self, event_id: int) -> Event | None:
        return await self.repo.get_by_id(event_id)

    async def list_by_project(
        self,
        project_id: uuid.UUID,
        *,
        level: EventLevel | None = None,
        component: str | None = None,
        since: datetime | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Event]:
        return await self.repo.list_by_project(
            project_id,
            level=level,
            component=component,
            since=since,
            offset=offset,
            limit=limit,
        )

    async def list_system_events(
        self,
        *,
        level: EventLevel | None = None,
        since: datetime | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Event]:
        return await self.repo.list_system_events(
            level=level,
            since=since,
            offset=offset,
            limit=limit,
        )

    # ------------------------------------------------------------------
    # Управление ключевыми словами
    # ------------------------------------------------------------------

    async def add_keyword(self, event_id: int, keyword: str) -> EventKeyword:
        """
        Добавить ключевое слово к событию.

        Поднимает 404, если событие не найдено.
        Идемпотентно: повторный вызов с существующим keyword вернёт запись без ошибки.
        """
        await self._require_event(event_id)
        return await self.repo.add_keyword(event_id, keyword)

    async def remove_keyword(self, event_id: int, keyword: str) -> None:
        """
        Удалить ключевое слово события.

        Поднимает 404, если событие или ключевое слово не найдено.
        """
        await self._require_event(event_id)
        deleted = await self.repo.remove_keyword(event_id, keyword)
        if not deleted:
            raise HTTPException(404, detail={"message": "Ключевое слово не найдено"})

    async def list_keywords(self, event_id: int) -> Sequence[EventKeyword]:
        """
        Получить список ключевых слов события.

        Поднимает 404, если событие не найдено.
        """
        await self._require_event(event_id)
        return await self.repo.list_keywords(event_id)
