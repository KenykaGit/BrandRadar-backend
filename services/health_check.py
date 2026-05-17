from __future__ import annotations

from typing import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from models import HealthCheck
from repositories import HealthCheckRepository
from schemas import HealthCheckCreate, HealthCheckUpdate


class HealthCheckService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = HealthCheckRepository(session)

    async def upsert(self, data: HealthCheckCreate) -> HealthCheck:
        return await self.repo.upsert(
            data.component,
            data.status,
            details=data.details,
        )

    async def get_by_component(self, component: str) -> HealthCheck | None:
        return await self.repo.get_by_component(component)

    async def get_all_statuses(self) -> Sequence[HealthCheck]:
        return await self.repo.get_all_statuses()

    async def update(self, component: str, data: HealthCheckUpdate) -> HealthCheck | None:
        existing = await self.repo.get_by_component(component)
        if existing is None:
            return None
        return await self.repo.update_by_id(
            existing.id,
            **data.model_dump(exclude_none=True),
        )

    async def is_system_healthy(self) -> bool:
        return await self.repo.is_system_healthy()
