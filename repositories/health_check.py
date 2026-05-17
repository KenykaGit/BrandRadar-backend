from __future__ import annotations

from typing import Sequence

from sqlalchemy import func, select

from models import HealthCheck, HealthStatus
from repositories.base import BaseRepository


class HealthCheckRepository(BaseRepository[HealthCheck]):
    model = HealthCheck

    async def upsert(
        self,
        component: str,
        status: HealthStatus,
        *,
        details: dict | None = None,
    ) -> HealthCheck:
        """Создаёт или обновляет запись health-компонента."""
        stmt = select(HealthCheck).where(HealthCheck.component == component)
        result = await self.session.execute(stmt)
        existing = result.scalar_one_or_none()

        if existing is not None:
            existing.status = status
            existing.details = details
            existing.checked_at = func.now()
            await self.session.flush()
            return existing

        return await self.create(
            component=component,
            status=status,
            details=details,
        )

    async def get_by_component(self, component: str) -> HealthCheck | None:
        stmt = select(HealthCheck).where(HealthCheck.component == component)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_all_statuses(self) -> Sequence[HealthCheck]:
        stmt = select(HealthCheck).order_by(HealthCheck.component)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def is_system_healthy(self) -> bool:
        """
        True, если есть хотя бы одна запись и нет компонентов в статусе unhealthy.

        При пустой таблице возвращает False — отсутствие данных не означает здоровью системы.
        """
        stmt_total = select(func.count(HealthCheck.id))
        total = (await self.session.execute(stmt_total)).scalar_one() or 0
        if total == 0:
            # Нет ни одной записи — система не сконфигурирована или не проверялась
            return False
        stmt_unhealthy = select(func.count(HealthCheck.id)).where(HealthCheck.status == HealthStatus.UNHEALTHY)
        unhealthy = (await self.session.execute(stmt_unhealthy)).scalar_one() or 0
        return unhealthy == 0
