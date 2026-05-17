from __future__ import annotations

import uuid
from datetime import datetime
from typing import Sequence

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from models import Source
from models.sources import CollectorStatus, SourceType
from repositories import ProjectRepository, SourceRepository
from schemas import SourceCreate, SourceUpdate

# Ключ в config, который должен быть уникален в рамках проекта+типа
_CONFIG_UNIQUE_KEYS: dict[SourceType, str] = {
    SourceType.RSS: "url",
    SourceType.TELEGRAM: "channel",
}


def _duplicate_message(exc_str: str) -> str:
    if "uq_source_project_type_name" in exc_str:
        return "Источник с таким именем уже существует для данного типа"
    return "Источник с такими данными уже существует"


class SourceService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = SourceRepository(session)
        self._projects = ProjectRepository(session)

    async def _require_project(self, project_id: uuid.UUID) -> None:
        if await self._projects.get_by_id(project_id) is None:
            raise HTTPException(404, detail={"message": "Проект не найден"})

    async def _check_config_duplicate(
        self,
        project_id: uuid.UUID,
        source_type: SourceType,
        config: dict,
        *,
        exclude_id: uuid.UUID | None = None,
    ) -> None:
        key = _CONFIG_UNIQUE_KEYS.get(source_type)
        if not key or key not in config:
            return
        existing = await self.repo.get_by_config_value(
            project_id, source_type, key, config[key], exclude_id=exclude_id
        )
        if existing:
            raise HTTPException(
                409,
                detail={
                    "code": "SOURCE_ALREADY_EXISTS",
                    "message": f"Источник с таким config.{key} уже существует для данного типа",
                },
            )

    async def create(self, data: SourceCreate, project_id: uuid.UUID) -> Source:
        await self._require_project(project_id)
        await self._check_config_duplicate(project_id, data.source_type, data.config)
        try:
            return await self.repo.create(**data.model_dump(), project_id=project_id)
        except IntegrityError as exc:
            raise HTTPException(
                409, detail={"code": "SOURCE_ALREADY_EXISTS", "message": _duplicate_message(str(exc))}
            ) from exc

    async def get(self, source_id: uuid.UUID) -> Source | None:
        return await self.repo.get_by_id(source_id)

    async def list_by_project(
        self,
        project_id: uuid.UUID,
        *,
        enabled_only: bool = False,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Source]:
        return await self.repo.list_by_project(
            project_id,
            enabled_only=enabled_only,
            offset=offset,
            limit=limit,
        )

    async def list_due_for_collection(self, stale_seconds: int = 300) -> Sequence[Source]:
        return await self.repo.list_due_for_collection(stale_seconds)

    async def update(
        self,
        source_id: uuid.UUID,
        data: SourceUpdate,
    ) -> Source | None:
        if data.config is not None:
            source = await self.repo.get_by_id(source_id)
            if source is None:
                return None
            await self._check_config_duplicate(
                source.project_id, source.source_type, data.config, exclude_id=source_id
            )
        try:
            return await self.repo.update_by_id(
                source_id,
                **data.model_dump(exclude_none=True),
            )
        except IntegrityError as exc:
            raise HTTPException(
                409, detail={"code": "SOURCE_ALREADY_EXISTS", "message": _duplicate_message(str(exc))}
            ) from exc

    async def set_collector_status(
        self,
        source_id: uuid.UUID,
        status: CollectorStatus,
        *,
        error_message: str | None = None,
        last_fetched_at: datetime | None = None,
    ) -> Source | None:
        return await self.repo.set_collector_status(
            source_id,
            status,
            error_message=error_message,
            last_fetched_at=last_fetched_at,
        )

    async def delete(self, source_id: uuid.UUID) -> bool:
        return await self.repo.delete_by_id(source_id)
