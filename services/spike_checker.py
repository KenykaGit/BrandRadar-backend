"""Проверка spike-алертов после каждого запуска пайплайна."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from models.brands import Brand
from models.events import EventLevel
from models.mentions import Sentiment
from repositories.alert import AlertRepository, AlertRuleRepository
from repositories.mention import MentionRepository
from schemas.alert import AlertCreate
from services.alert_bus import publish
from services.event_logger import log_alert_event

logger = logging.getLogger(__name__)


async def check_spike_alerts(brand_id, session: AsyncSession) -> list:
    """Проверяет все активные правила для бренда и создаёт алерты при всплеске.

    Возвращает список созданных алертов.
    """
    mention_repo = MentionRepository(session)
    rule_repo = AlertRuleRepository(session)
    alert_repo = AlertRepository(session)

    brand_row = await session.execute(select(Brand).where(Brand.id == brand_id))
    brand = brand_row.scalar_one_or_none()
    if brand is None:
        return []

    rules = await rule_repo.list_by_brand(brand_id, enabled_only=True)
    if not rules:
        return []

    now = datetime.now(timezone.utc)
    created_alerts = []

    for rule in rules:
        window_start = now - timedelta(seconds=rule.window_seconds)

        # Безопасная конвертация sentiment_filter — защита от некорректных данных в БД
        if rule.sentiment_filter:
            try:
                sentiment = Sentiment(rule.sentiment_filter.value)
            except (ValueError, AttributeError):
                logger.error(
                    "Некорректное значение sentiment_filter для правила %s: %s",
                    rule.id,
                    rule.sentiment_filter,
                )
                continue
        else:
            sentiment = None

        count = await mention_repo.count_in_window(
            brand_id,
            window_start,
            sentiment=sentiment,
        )

        if count < rule.threshold:
            continue

        # Атомарное обновление last_fired_at — исключает race condition между
        # проверкой cooldown и созданием алерта при конкурентных запросах
        fired = await rule_repo.touch_last_fired_if_cooldown_expired(
            rule.id,
            fired_at=now,
            cooldown_seconds=rule.cooldown_seconds,
        )
        if not fired:
            # Другой воркер успел сработать первым — cooldown ещё активен
            logger.debug(
                "Правило %s в cooldown (проиграли гонку), пропускаем",
                rule.id,
            )
            continue

        # Всплеск зафиксирован — создаём алерт
        sentiment_part = f" ({rule.sentiment_filter.value})" if rule.sentiment_filter else ""
        alert_data = AlertCreate(
            project_id=brand.project_id,
            brand_id=brand_id,
            title=f"Всплеск упоминаний: {brand.name}{sentiment_part}",
            message=(
                f"{count} упоминаний за последние " f"{rule.window_seconds // 60} мин — " f"порог {rule.threshold}"
            ),
            threshold=rule.threshold,
            window_seconds=rule.window_seconds,
            cooldown_seconds=rule.cooldown_seconds,
            actual_count=count,
        )
        alert = await alert_repo.create(**alert_data.model_dump())
        await publish({"id": str(alert.id), "title": alert_data.title, "message": alert_data.message})

        logger.info(
            "Spike-алерт создан для бренда %s: %d упоминаний (порог %d)",
            brand.name,
            count,
            rule.threshold,
        )
        created_alerts.append(alert)

        # Логируем создание алерта в журнал событий — категория Alert
        await log_alert_event(
            session,
            level=EventLevel.WARNING,
            message=alert_data.title,
            project_id=brand.project_id,
            details=(f"{count} упоминаний за {rule.window_seconds // 60} мин " f"(порог {rule.threshold})"),
            extra={
                "alert_id": str(alert.id),
                "brand_id": str(brand_id),
                "actual_count": count,
                "threshold": rule.threshold,
                "window_seconds": rule.window_seconds,
            },
        )

    return created_alerts
