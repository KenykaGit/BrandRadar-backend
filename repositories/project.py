from typing import Sequence

from sqlalchemy import select

from models.projects import Project
from repositories.base import BaseRepository


class ProjectRepository(BaseRepository[Project]):
    model = Project

    async def list_active(
        self,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Project]:
        stmt = (
            select(Project)
            .where(Project.is_active.is_(True))
            .order_by(Project.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()
