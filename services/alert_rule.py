from __future__ import annotations

import uuid
from datetime import datetime
from typing import Sequence

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from models import AlertRule
from repositories import AlertRuleRepository, BrandRepository
from schemas import AlertRuleCreate, AlertRuleUpdate


class AlertRuleService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = AlertRuleRepository(session)
        self._brands = BrandRepository(session)

    async def _require_brand(self, brand_id: uuid.UUID) -> None:
        if await self._brands.get_by_id(brand_id) is None:
            raise HTTPException(404, detail={"message": "Бренд не найден"})

    async def create(self, data: AlertRuleCreate) -> AlertRule:
        await self._require_brand(data.brand_id)
        return await self.repo.create(**data.model_dump())

    async def get(self, rule_id: uuid.UUID) -> AlertRule | None:
        return await self.repo.get_by_id(rule_id)

    async def list_by_brand(
        self,
        brand_id: uuid.UUID,
        *,
        enabled_only: bool = True,
    ) -> Sequence[AlertRule]:
        return await self.repo.list_by_brand(brand_id, enabled_only=enabled_only)

    async def list_active_rules(self) -> Sequence[AlertRule]:
        return await self.repo.list_active_rules()

    async def update(
        self,
        rule_id: uuid.UUID,
        data: AlertRuleUpdate,
    ) -> AlertRule | None:
        return await self.repo.update_by_id(
            rule_id,
            **data.model_dump(exclude_none=True),
        )

    async def is_in_cooldown(self, rule: AlertRule) -> bool:
        return await self.repo.is_in_cooldown(rule)

    async def touch_last_fired(
        self,
        rule_id: uuid.UUID,
        fired_at: datetime | None = None,
    ) -> None:
        await self.repo.touch_last_fired(rule_id, fired_at)

    async def delete(self, rule_id: uuid.UUID) -> bool:
        return await self.repo.delete_by_id(rule_id)
