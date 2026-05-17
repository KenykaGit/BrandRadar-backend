from __future__ import annotations

import uuid
from typing import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from models import Project
from repositories import ProjectRepository
from schemas import ProjectCreate, ProjectUpdate


class ProjectService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = ProjectRepository(session)

    async def create(self, data: ProjectCreate) -> Project:
        return await self.repo.create(**data.model_dump())

    async def get(self, project_id: uuid.UUID) -> Project | None:
        return await self.repo.get_by_id(project_id)

    async def list_active(
        self,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Project]:
        return await self.repo.list_active(offset=offset, limit=limit)

    async def update(
        self,
        project_id: uuid.UUID,
        data: ProjectUpdate,
    ) -> Project | None:
        return await self.repo.update_by_id(
            project_id,
            **data.model_dump(exclude_none=True),
        )

    async def delete(self, project_id: uuid.UUID) -> bool:
        return await self.repo.delete_by_id(project_id)
