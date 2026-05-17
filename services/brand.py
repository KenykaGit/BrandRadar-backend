from __future__ import annotations

import uuid
from typing import Sequence

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from models import Brand
from repositories import BrandRepository, ProjectRepository
from schemas.brand import BrandCreate, BrandUpdate


class BrandService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = BrandRepository(session)
        self._projects = ProjectRepository(session)

    async def _require_project(self, project_id: uuid.UUID) -> None:
        if await self._projects.get_by_id(project_id) is None:
            raise HTTPException(404, detail={"message": "Проект не найден"})

    async def create(self, project_id: uuid.UUID, data: BrandCreate) -> Brand:
        """Создаёт бренд и задаёт ключевые слова.

        Возвращает бренд с eager-loaded коллекциями ключевых слов — дополнительный
        вызов get_with_keywords() в роутере не нужен.
        """
        await self._require_project(project_id)
        brand = await self.repo.create(
            project_id=project_id,
            name=data.name,
        )
        # replace_keywords теперь возвращает бренд с загруженными коллекциями;
        # не делаем дополнительный SELECT в роутере через get_with_keywords().
        result = await self.repo.replace_keywords(
            brand.id,
            keywords=data.keywords,
            exclusions=data.exclusions,
            risk_keywords=data.risk_keywords,
            positive_keywords=data.positive_keywords,
        )
        # result не может быть None — brand только что создан
        return result or brand

    async def get(self, brand_id: uuid.UUID) -> Brand | None:
        return await self.repo.get_by_id(brand_id)

    async def get_with_keywords(self, brand_id: uuid.UUID) -> Brand | None:
        return await self.repo.get_with_keywords(brand_id)

    async def get_by_name(self, project_id: uuid.UUID, name: str) -> Brand | None:
        return await self.repo.get_by_name(project_id, name)

    async def list_by_project(
        self,
        project_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Brand]:
        return await self.repo.list_by_project(project_id, offset=offset, limit=limit)

    async def update(
        self,
        brand_id: uuid.UUID,
        data: BrandUpdate,
    ) -> Brand | None:
        fields = data.model_dump(
            exclude_none=True,
            exclude={"keywords", "exclusions", "risk_keywords", "positive_keywords"},
        )
        if fields:
            brand = await self.repo.update_by_id(brand_id, **fields)
            if brand is None:
                return None
        return await self.repo.replace_keywords(
            brand_id,
            keywords=data.keywords if data.keywords is not None else None,
            exclusions=data.exclusions if data.exclusions is not None else None,
            risk_keywords=data.risk_keywords if data.risk_keywords is not None else None,
            positive_keywords=data.positive_keywords if data.positive_keywords is not None else None,
        )

    async def delete(self, brand_id: uuid.UUID) -> bool:
        return await self.repo.delete_by_id(brand_id)
