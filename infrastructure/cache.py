"""Инфраструктурный слой для Redis-кэша.

Предоставляет:
  - RedisCache — async клиент с graceful degradation (работает без Redis)
  - cached_analytics() — декоратор для кэширования результатов аналитических эндпоинтов
  - cache — глобальный синглтон, инициализируется в lifespan FastAPI

Принципы:
  - Если Redis недоступен (REDIS_URL не задан или соединение упало), все операции
    тихо деградируют: get() возвращает None, set() ничего не делает.
  - Данные кэшируются как JSON через стандартный json модуль.
  - TTL задаётся через ANALYTICS_CACHE_TTL_SECONDS (default 30 сек).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from decouple import config

logger = logging.getLogger(__name__)

# TTL кэша аналитики по умолчанию 30 сек — дашборды обновляются часто,
# но запрашивают одни и те же данные много раз подряд.
# Увеличь до 60-120 сек если нагрузка на БД слишком высока.
ANALYTICS_CACHE_TTL_SECONDS: int = config("ANALYTICS_CACHE_TTL_SECONDS", default=30, cast=int)
REDIS_URL: str | None = config("REDIS_URL", default=None)


class RedisCache:
    """Async Redis-клиент с graceful degradation.

    При отсутствии REDIS_URL или ошибке подключения — работает как no-op:
    get() всегда возвращает None, set() ничего не делает.
    Это гарантирует, что API продолжает работать без Redis.
    """

    def __init__(self) -> None:
        self._client = None
        self._available = False

    async def connect(self, url: str | None = None) -> None:
        """Инициализирует соединение с Redis. Вызывается в lifespan FastAPI."""
        redis_url = url or REDIS_URL
        if not redis_url:
            logger.info("REDIS_URL не задан — кэш аналитики отключён")
            return

        try:
            import redis.asyncio as aioredis

            # decode_responses=True: ключи и значения возвращаются как str, не bytes
            self._client = aioredis.from_url(
                redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            # Проверяем соединение
            await self._client.ping()
            self._available = True
            logger.info("Redis подключён: %s", redis_url)
        except Exception as exc:
            logger.warning("Redis недоступен (%s) — кэш аналитики отключён", exc)
            self._client = None
            self._available = False

    async def close(self) -> None:
        """Закрывает соединение с Redis. Вызывается при завершении lifespan."""
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception as exc:
                logger.warning("Ошибка при закрытии Redis соединения: %s", exc)
            finally:
                self._client = None
                self._available = False

    async def get(self, key: str) -> Any | None:
        """Получает значение по ключу. Возвращает None при ошибке или промахе кэша."""
        if not self._available or self._client is None:
            return None
        try:
            raw = await self._client.get(key)
            if raw is None:
                return None
            return json.loads(raw)
        except Exception as exc:
            logger.warning("Redis get('%s') ошибка: %s", key, exc)
            return None

    async def set(self, key: str, value: Any, ttl: int = ANALYTICS_CACHE_TTL_SECONDS) -> None:
        """Сохраняет значение по ключу с TTL (секунды). При ошибке — no-op."""
        if not self._available or self._client is None:
            return
        try:
            serialized = json.dumps(value, default=str)
            await self._client.setex(key, ttl, serialized)
        except Exception as exc:
            logger.warning("Redis set('%s') ошибка: %s", key, exc)

    async def delete(self, key: str) -> None:
        """Удаляет ключ из кэша. При ошибке — no-op."""
        if not self._available or self._client is None:
            return
        try:
            await self._client.delete(key)
        except Exception as exc:
            logger.warning("Redis delete('%s') ошибка: %s", key, exc)

    async def delete_pattern(self, pattern: str) -> None:
        """Удаляет все ключи, соответствующие паттерну. При ошибке — no-op.

        Использует SCAN вместо KEYS — не блокирует Redis при большом количестве ключей.
        """
        if not self._available or self._client is None:
            return
        try:
            cursor = 0
            while True:
                cursor, keys = await self._client.scan(cursor=cursor, match=pattern, count=100)
                if keys:
                    await self._client.delete(*keys)
                if cursor == 0:
                    break
        except Exception as exc:
            logger.warning("Redis delete_pattern('%s') ошибка: %s", pattern, exc)

    @property
    def is_available(self) -> bool:
        """True если Redis подключён и доступен."""
        return self._available


# Глобальный синглтон — инициализируется в lifespan, используется в роутерах
cache = RedisCache()
