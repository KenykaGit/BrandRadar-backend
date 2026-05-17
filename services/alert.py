from __future__ import annotations

import uuid
from typing import Sequence

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from models import Alert
from models.alerts import AlertStatus
from repositories import AlertRepository, BrandRepository, MentionClusterRepository, ProjectRepository
from repositories.alert import InvalidStateTransition
from schemas import AlertCreate


class AlertService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = AlertRepository(session)
        self._projects = ProjectRepository(session)
        self._brands = BrandRepository(session)
        self._clusters = MentionClusterRepository(session)

    async def _require_project(self, project_id: uuid.UUID) -> None:
        if await self._projects.get_by_id(project_id) is None:
            raise HTTPException(404, detail={"message": "Проект не найден"})

    async def _require_brand(self, brand_id: uuid.UUID) -> None:
        if await self._brands.get_by_id(brand_id) is None:
            raise HTTPException(404, detail={"message": "Бренд не найден"})

    async def _require_cluster(self, cluster_id: uuid.UUID) -> None:
        if await self._clusters.get_by_id(cluster_id) is None:
            raise HTTPException(404, detail={"message": "Кластер не найден"})

    async def create(self, data: AlertCreate) -> Alert:
        await self._require_project(data.project_id)
        if data.brand_id is not None:
            await self._require_brand(data.brand_id)
        if data.cluster_id is not None:
            await self._require_cluster(data.cluster_id)
        return await self.repo.create(**data.model_dump())

    async def get(self, alert_id: uuid.UUID) -> Alert | None:
        return await self.repo.get_by_id(alert_id)

    async def list_by_project(
        self,
        project_id: uuid.UUID,
        *,
        show_resolved: bool = False,
        offset: int = 0,
        limit: int = 50,
    ) -> Sequence[Alert]:
        return await self.repo.list_by_project(
            project_id,
            show_resolved=show_resolved,
            offset=offset,
            limit=limit,
        )

    async def last_fired_for_brand(self, brand_id: uuid.UUID) -> Alert | None:
        return await self.repo.last_fired_for_brand(brand_id)

    async def acknowledge(self, alert_id: uuid.UUID) -> Alert | None:
        """Подтверждает алерт. Конвертирует доменное исключение в HTTP 409.

        Передаём code явно в detail, чтобы parse_error мог перекрыть
        дефолтный "EMAIL_ALREADY_EXISTS" из CONFLICT_409.
        """
        try:
            return await self.repo.acknowledge(alert_id)
        except InvalidStateTransition as exc:
            raise HTTPException(
                status_code=409,
                detail={"code": "INVALID_STATE_TRANSITION", "message": str(exc)},
            ) from exc

    async def resolve(self, alert_id: uuid.UUID) -> Alert | None:
        """Закрывает алерт. Конвертирует доменное исключение в HTTP 409.

        Передаём code явно в detail, чтобы parse_error мог перекрыть
        дефолтный "EMAIL_ALREADY_EXISTS" из CONFLICT_409.
        """
        try:
            return await self.repo.resolve(alert_id)
        except InvalidStateTransition as exc:
            raise HTTPException(
                status_code=409,
                detail={"code": "INVALID_STATE_TRANSITION", "message": str(exc)},
            ) from exc
