from __future__ import annotations

import uuid
from datetime import datetime
from typing import Sequence

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from models import MentionCluster
from repositories import MentionClusterRepository, ProjectRepository
from schemas import MentionClusterCreate, MentionClusterUpdate


class MentionClusterService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = MentionClusterRepository(session)
        self._projects = ProjectRepository(session)

    async def _require_project(self, project_id: uuid.UUID) -> None:
        if await self._projects.get_by_id(project_id) is None:
            raise HTTPException(404, detail={"message": "Проект не найден"})

    async def create(self, data: MentionClusterCreate) -> MentionCluster:
        await self._require_project(data.project_id)
        return await self.repo.create(**data.model_dump())

    async def get(self, cluster_id: uuid.UUID) -> MentionCluster | None:
        return await self.repo.get_by_id(cluster_id)

    async def get_with_mentions(self, cluster_id: uuid.UUID) -> MentionCluster | None:
        return await self.repo.get_with_mentions(cluster_id)

    async def list_by_project(
        self,
        project_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> Sequence[MentionCluster]:
        return await self.repo.list_by_project(project_id, offset=offset, limit=limit)

    async def update(
        self,
        cluster_id: uuid.UUID,
        data: MentionClusterUpdate,
    ) -> MentionCluster | None:
        return await self.repo.update_by_id(
            cluster_id,
            **data.model_dump(exclude_none=True),
        )

    async def increment_count(
        self,
        cluster_id: uuid.UUID,
        *,
        last_seen_at: datetime | None = None,
    ) -> None:
        await self.repo.increment_count(cluster_id, last_seen_at=last_seen_at)

    async def delete(self, cluster_id: uuid.UUID) -> bool:
        return await self.repo.delete_by_id(cluster_id)
