import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

from sqlalchemy import func, select

from models import Mention, Source
from models.sources import CollectorStatus, SourceType

from .base import BaseRepository


class SourceRepository(BaseRepository[Source]):
    model = Source

    async def list_by_project(
        self,
        project_id: uuid.UUID,
        *,
        enabled_only: bool = False,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Source]:
        stmt = select(Source).where(Source.project_id == project_id)
        if enabled_only:
            stmt = stmt.where(Source.is_enabled.is_(True))
        stmt = stmt.order_by(Source.created_at.desc()).offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def get_by_config_value(
        self,
        project_id: uuid.UUID,
        source_type: SourceType,
        config_key: str,
        config_value: str,
        *,
        exclude_id: uuid.UUID | None = None,
    ) -> Source | None:
        """Ищет источник в проекте с заданным значением config[config_key]."""
        stmt = select(Source).where(
            Source.project_id == project_id,
            Source.source_type == source_type,
            Source.config[config_key].astext == config_value,
        )
        if exclude_id is not None:
            stmt = stmt.where(Source.id != exclude_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def set_collector_status(
        self,
        source_id: uuid.UUID,
        status: CollectorStatus,
        *,
        error_message: str | None = None,
        last_fetched_at: datetime | None = None,
    ) -> Source | None:
        updates: dict[str, Any] = {"collector_status": status}
        if error_message is not None:
            updates["error_message"] = error_message
        if last_fetched_at is not None:
            updates["last_fetched_at"] = last_fetched_at
        if status != CollectorStatus.ERROR:
            updates["error_message"] = None
        return await self.update_by_id(source_id, **updates)

    async def get_latest_mention_date(
        self,
        source_id: uuid.UUID,
    ) -> datetime | None:
        """Возвращает максимальную published_at среди всех упоминаний источника.

        Используется при первом запуске коллектора (last_fetched_at is None),
        чтобы начать сбор с момента последней известной записи, а не загружать
        ограниченный начальный батч.

        Возвращает None, если упоминаний для этого источника ещё нет.
        """
        stmt = select(func.max(Mention.published_at)).where(Mention.source_id == source_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_due_for_collection(
        self,
        stale_seconds: int = 300,
    ) -> Sequence[Source]:
        """Источники, которые пора опросить (enabled, не running, устарели)."""
        # Используем timezone-aware UTC, чтобы корректно сравнивать с полем DateTime(timezone=True)
        threshold = datetime.now(timezone.utc) - timedelta(seconds=stale_seconds)
        stmt = (
            select(Source)
            .filter(
                Source.is_enabled.is_(True),
                Source.collector_status != CollectorStatus.RUNNING,
                ((Source.last_fetched_at.is_(None)) | (Source.last_fetched_at < threshold)),
            )
            .order_by(Source.last_fetched_at.asc().nulls_first())
        )
        result = await self.session.scalars(stmt)
        return result.all()
