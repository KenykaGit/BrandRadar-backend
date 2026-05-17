from __future__ import annotations

import uuid
from typing import Sequence

from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload

from models import Brand, BrandExclusion, BrandKeyword, BrandPositiveKeyword, BrandRiskKeyword
from repositories.base import BaseRepository


class BrandRepository(BaseRepository[Brand]):
    model = Brand

    async def list_by_project(
        self,
        project_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Brand]:
        stmt = (
            select(Brand)
            .options(
                selectinload(Brand.keywords),
                selectinload(Brand.exclusions),
                selectinload(Brand.risk_keywords),
                selectinload(Brand.positive_keywords),
            )
            .where(Brand.project_id == project_id)
            .order_by(Brand.name)
            .offset(offset)
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def get_by_name(
        self,
        project_id: uuid.UUID,
        name: str,
    ) -> Brand | None:
        stmt = select(Brand).where(
            Brand.project_id == project_id,
            Brand.name == name,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_with_keywords(self, brand_id: uuid.UUID) -> Brand | None:
        stmt = (
            select(Brand)
            .options(
                selectinload(Brand.keywords),
                selectinload(Brand.exclusions),
                selectinload(Brand.risk_keywords),
                selectinload(Brand.positive_keywords),
            )
            .where(Brand.id == brand_id)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def replace_keywords(
        self,
        brand_id: uuid.UUID,
        *,
        keywords: list[str] | None = None,
        exclusions: list[str] | None = None,
        risk_keywords: list[str] | None = None,
        positive_keywords: list[str] | None = None,
    ) -> Brand | None:
        """Полная замена списков ключевых слов (delete + insert).

        После замены возвращает бренд с жадно загруженными коллекциями ключевых слов,
        чтобы вызывающий код (роутер) не делал дополнительный get_with_keywords() —
        это устраняет лишний SELECT после каждого create/update бренда.
        """
        # Используем get_with_keywords вместо get_by_id, чтобы после flush
        # сессия уже знала о коллекциях и не инициировала lazy-load при сериализации
        brand = await self.get_with_keywords(brand_id)
        if brand is None:
            return None

        if keywords is not None:
            await self.session.execute(delete(BrandKeyword).where(BrandKeyword.brand_id == brand_id))
            self.session.add_all([BrandKeyword(brand_id=brand_id, value=v) for v in keywords])

        if exclusions is not None:
            await self.session.execute(delete(BrandExclusion).where(BrandExclusion.brand_id == brand_id))
            self.session.add_all([BrandExclusion(brand_id=brand_id, value=v) for v in exclusions])

        if risk_keywords is not None:
            await self.session.execute(delete(BrandRiskKeyword).where(BrandRiskKeyword.brand_id == brand_id))
            self.session.add_all([BrandRiskKeyword(brand_id=brand_id, value=v) for v in risk_keywords])

        if positive_keywords is not None:
            await self.session.execute(
                delete(BrandPositiveKeyword).where(BrandPositiveKeyword.brand_id == brand_id)
            )
            self.session.add_all([BrandPositiveKeyword(brand_id=brand_id, value=v) for v in positive_keywords])

        await self.session.flush()
        # После delete+insert перечитываем бренд с selectinload, чтобы коллекции
        # были eager-loaded до закрытия сессии — refresh() не загружает relationships.
        return await self.get_with_keywords(brand_id)
