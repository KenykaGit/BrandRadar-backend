from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Sequence

from sqlalchemy import func, or_, select, update

from models import Alert, AlertRule, AlertStatus
from repositories.base import BaseRepository


class InvalidStateTransition(Exception):
    """Недопустимый переход состояния алерта.

    Выбрасывается репозиторием при попытке невалидного перехода (например,
    RESOLVED → ACKNOWLEDGED).  Сервисный слой конвертирует это исключение
    в HTTP 409 Conflict — репозиторий не должен знать о HTTP-протоколе.
    """


class AlertRepository(BaseRepository[Alert]):
    model = Alert

    async def list_by_project(
        self,
        project_id: uuid.UUID,
        *,
        show_resolved: bool = False,
        offset: int = 0,
        limit: int = 50,
    ) -> Sequence[Alert]:
        stmt = select(Alert).where(Alert.project_id == project_id)
        if not show_resolved:
            stmt = stmt.where(Alert.status != "resolved")
        stmt = stmt.order_by(Alert.fired_at.desc()).offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def acknowledge(self, alert_id: uuid.UUID) -> Alert | None:
        """Атомарно переводит алерт в статус ACKNOWLEDGED.

        Использует UPDATE WHERE вместо read-check-write, устраняя TOCTOU-race condition:
        при конкурентных запросах один UPDATE «победит», другой получит rowcount=0.

        Допустимые переходы: FIRED → ACKNOWLEDGED, ACKNOWLEDGED → ACKNOWLEDGED (идемпотентно).
        Попытка перейти из RESOLVED вызовет InvalidStateTransition —
        сервисный слой преобразует его в HTTP 409.
        """
        stmt = (
            update(Alert)
            .where(
                Alert.id == alert_id,
                # Разрешаем переход из любого статуса, кроме RESOLVED
                Alert.status != AlertStatus.RESOLVED,
            )
            .values(
                status=AlertStatus.ACKNOWLEDGED,
                acknowledged_at=func.now(),
            )
        )
        result = await self.session.execute(stmt)
        await self.session.flush()

        if result.rowcount == 0:
            # Нет затронутых строк: алерт не найден, либо статус — RESOLVED
            existing = await self.get_by_id(alert_id)
            if existing is None:
                return None
            raise InvalidStateTransition("Нельзя подтвердить закрытый алерт (статус resolved)")

        # Перечитываем после flush, чтобы получить актуальные серверные значения
        return await self.get_by_id(alert_id)

    async def resolve(self, alert_id: uuid.UUID) -> Alert | None:
        """Атомарно переводит алерт в статус RESOLVED.

        Использует UPDATE WHERE вместо read-check-write, устраняя TOCTOU-race condition.

        Допустимые переходы: FIRED → RESOLVED, ACKNOWLEDGED → RESOLVED.
        Попытка повторно закрыть уже закрытый алерт вызовет InvalidStateTransition —
        сервисный слой преобразует её в HTTP 409.
        """
        stmt = (
            update(Alert)
            .where(
                Alert.id == alert_id,
                # Разрешаем переход из любого статуса, кроме RESOLVED
                Alert.status != AlertStatus.RESOLVED,
            )
            .values(
                status=AlertStatus.RESOLVED,
                resolved_at=func.now(),
            )
        )
        result = await self.session.execute(stmt)
        await self.session.flush()

        if result.rowcount == 0:
            # Нет затронутых строк: алерт не найден, либо статус — RESOLVED
            existing = await self.get_by_id(alert_id)
            if existing is None:
                return None
            raise InvalidStateTransition("Алерт уже закрыт (статус resolved)")

        # Перечитываем после flush, чтобы получить актуальные серверные значения
        return await self.get_by_id(alert_id)

    async def last_fired_for_brand(
        self,
        brand_id: uuid.UUID,
    ) -> Alert | None:
        stmt = select(Alert).where(Alert.brand_id == brand_id).order_by(Alert.fired_at.desc()).limit(1)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()


class AlertRuleRepository(BaseRepository[AlertRule]):
    model = AlertRule

    async def list_by_brand(
        self,
        brand_id: uuid.UUID,
        *,
        enabled_only: bool = True,
    ) -> Sequence[AlertRule]:
        stmt = select(AlertRule).where(AlertRule.brand_id == brand_id)
        if enabled_only:
            stmt = stmt.where(AlertRule.is_enabled.is_(True))
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def list_active_rules(self) -> Sequence[AlertRule]:
        """Все активные правила (для фонового spike-чекера)."""
        stmt = select(AlertRule).where(AlertRule.is_enabled.is_(True))
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def touch_last_fired(
        self,
        rule_id: uuid.UUID,
        fired_at: datetime | None = None,
    ) -> None:
        """Обновляет метку последнего срабатывания правила."""
        stmt = update(AlertRule).where(AlertRule.id == rule_id).values(last_fired_at=fired_at or func.now())
        await self.session.execute(stmt)

    async def touch_last_fired_if_cooldown_expired(
        self,
        rule_id: uuid.UUID,
        fired_at: datetime,
        cooldown_seconds: int,
    ) -> bool:
        """
        Атомарно обновляет last_fired_at только если cooldown истёк.

        Использует UPDATE WHERE для исключения race condition между
        проверкой cooldown и фиксацией срабатывания.

        Возвращает True если обновление произошло (т.е. cooldown истёк).
        """
        # Вычисляем порог cooldown на стороне Python — полностью параметризовано,
        # без text() и f-string интерполяции, не привязываясь к SQL-диалекту.
        cooldown_threshold = fired_at - timedelta(seconds=cooldown_seconds)
        stmt = (
            update(AlertRule)
            .where(
                AlertRule.id == rule_id,
                or_(
                    AlertRule.last_fired_at.is_(None),
                    AlertRule.last_fired_at < cooldown_threshold,
                ),
            )
            .values(last_fired_at=fired_at)
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        return result.rowcount > 0

    async def is_in_cooldown(self, rule: AlertRule) -> bool:
        """Проверяет, не находится ли правило в cooldown-периоде.

        Использует timezone-aware UTC время для корректного сравнения
        с last_fired_at, которое хранится в UTC.
        """
        if rule.last_fired_at is None:
            return False
        cooldown_end = rule.last_fired_at + timedelta(seconds=rule.cooldown_seconds)
        return datetime.now(timezone.utc) < cooldown_end
