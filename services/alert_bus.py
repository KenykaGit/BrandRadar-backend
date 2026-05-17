"""Внутренняя шина событий для рассылки spike-алертов подключённым SSE-клиентам."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator

logger = logging.getLogger(__name__)

# Список активных очередей — по одной на каждого подключённого клиента
_subscribers: list[asyncio.Queue[dict]] = []


async def publish(alert: dict) -> None:
    """Разослать алерт всем подключённым клиентам."""
    for q in _subscribers:
        await q.put(alert)
    logger.debug("Алерт опубликован %d подписчикам", len(_subscribers))


async def subscribe() -> AsyncGenerator[dict, None]:
    """Подписаться на поток алертов. Генератор завершается при отключении клиента."""
    q: asyncio.Queue[dict] = asyncio.Queue()
    _subscribers.append(q)
    logger.debug("SSE-клиент подключился, всего подписчиков: %d", len(_subscribers))
    try:
        while True:
            yield await q.get()
    finally:
        _subscribers.remove(q)
        logger.debug("SSE-клиент отключился, всего подписчиков: %d", len(_subscribers))
