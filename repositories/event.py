from __future__ import annotations

import uuid
from datetime import datetime
from typing import Sequence

from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload

from models import Event
from models.events import EventKeyword, EventLevel
from repositories.base import BaseRepository


class EventRepository(BaseRepository[Event]):
    model = Event

    async def log(
        self,
        *,
        level: EventLevel,
        component: str,
        message: str,
        project_id: uuid.UUID | None = None,
        payload: dict | None = None,
    ) -> Event:
        return await self.create(
            level=level,
            component=component,
            message=message,
            project_id=project_id,
            payload=payload,
        )

    async def get_by_id(self, entity_id: int) -> Event | None:  # type: ignore[override]
        """Получить событие по ID с eager-загрузкой keywords."""
        stmt = (
            select(Event)
            .where(Event.id == entity_id)
            .options(selectinload(Event.keywords))
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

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
        stmt = (
            select(Event)
            .where(Event.project_id == project_id)
            .options(selectinload(Event.keywords))
        )
        if level is not None:
            stmt = stmt.where(Event.level == level)
        if component is not None:
            stmt = stmt.where(Event.component == component)
        if since is not None:
            stmt = stmt.where(Event.created_at >= since)
        stmt = stmt.order_by(Event.created_at.desc()).offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def list_system_events(
        self,
        *,
        level: EventLevel | None = None,
        since: datetime | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Event]:
        """Глобальные события (project_id IS NULL)."""
        stmt = (
            select(Event)
            .where(Event.project_id.is_(None))
            .options(selectinload(Event.keywords))
        )
        if level is not None:
            stmt = stmt.where(Event.level == level)
        if since is not None:
            stmt = stmt.where(Event.created_at >= since)
        stmt = stmt.order_by(Event.created_at.desc()).offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    # ------------------------------------------------------------------
    # Методы управления ключевыми словами
    # ------------------------------------------------------------------

    async def add_keyword(self, event_id: int, keyword: str) -> EventKeyword:
        """
        Добавить ключевое слово к событию.

        Если keyword уже существует для данного event_id — возвращает
        существующую запись без дублирования (идемпотентная операция).
        """
        # Проверяем, не существует ли уже такое ключевое слово
        existing = await self._find_keyword(event_id, keyword)
        if existing is not None:
            return existing

        kw = EventKeyword(event_id=event_id, keyword=keyword)
        self.session.add(kw)
        await self.session.flush()
        await self.session.refresh(kw)
        return kw

    async def remove_keyword(self, event_id: int, keyword: str) -> bool:
        """
        Удалить ключевое слово события.

        Возвращает True если запись была удалена, False если не найдена.
        """
        stmt = (
            delete(EventKeyword)
            .where(EventKeyword.event_id == event_id)
            .where(EventKeyword.keyword == keyword)
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        return result.rowcount > 0

    async def list_keywords(self, event_id: int) -> Sequence[EventKeyword]:
        """Получить список всех ключевых слов события."""
        stmt = (
            select(EventKeyword)
            .where(EventKeyword.event_id == event_id)
            .order_by(EventKeyword.keyword)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def _find_keyword(self, event_id: int, keyword: str) -> EventKeyword | None:
        """Найти конкретное ключевое слово по event_id и значению."""
        stmt = (
            select(EventKeyword)
            .where(EventKeyword.event_id == event_id)
            .where(EventKeyword.keyword == keyword)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()
