"""
Базовый HTTP-клиент для коллекторов новостей с поддержкой retry и backoff.
"""

import asyncio
import logging
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

# Глобальный HTTP-клиент для переиспользования соединений
_http_client: Optional[httpx.AsyncClient] = None


def set_http_client(client: httpx.AsyncClient) -> None:
    """
    Устанавливает глобальный HTTP-клиент.
    Вызывается из lifespan приложения (app/main.py).

    Args:
        client: AsyncClient для использования во всех запросах
    """
    global _http_client
    _http_client = client


def reset_http_client() -> None:
    """
    Обнуляет глобальный HTTP-клиент.
    Вызывается из lifespan приложения при shutdown.
    Предотвращает использование закрытого соединения после завершения lifespan.
    """
    global _http_client
    _http_client = None


def get_http_client() -> httpx.AsyncClient:
    """
    Возвращает глобальный HTTP-клиент.
    Гарантирует наличие инициализированного клиента.

    Returns:
        AsyncClient для выполнения HTTP-запросов

    Raises:
        RuntimeError: Если клиент не инициализирован
    """
    if _http_client is None:
        raise RuntimeError(
            "HTTP-клиент не инициализирован. " "Убедитесь, что вызывается set_http_client в lifespan приложения."
        )
    return _http_client


class HTTPClientError(Exception):
    """Исключение для ошибок HTTP-клиента."""

    pass


async def fetch_with_retry(url: str, timeout: float = 10.0, max_retries: int = 3) -> str:
    """
    Загружает URL с поддержкой автоматического retry и экспоненциальной задержкой.
    Использует переиспользуемый глобальный HTTP-клиент.

    Args:
        url: URL для загрузки
        timeout: Таймаут запроса в секундах (по умолчанию 10)
        max_retries: Максимальное количество попыток (по умолчанию 3)

    Returns:
        Текстовое содержимое ответа (body)

    Raises:
        HTTPClientError: Если после всех попыток не удалось получить ответ
    """
    # Текущая задержка между попытками (начинаем с 1 секунды)
    current_delay = 1.0
    # Множитель для экспоненциального backoff
    backoff_factor = 2

    client = get_http_client()

    for attempt in range(1, max_retries + 1):
        try:
            # DEBUG: детали каждого отдельного запроса не нужны в продакшн-логах
            logger.debug("Попытка %d/%d: загрузка %s", attempt, max_retries, url)
            # Переиспользуем существующее соединение из connection pool
            response = await client.get(url, timeout=timeout)
            response.raise_for_status()
            logger.debug("Успешная загрузка %s", url)
            return response.text

        except (httpx.TimeoutException, httpx.RequestError, httpx.HTTPStatusError) as exc:
            # Если это последняя попытка, то выбрасываем исключение
            if attempt == max_retries:
                logger.error("Ошибка после %d попыток при загрузке %s: %s", max_retries, url, exc, exc_info=True)
                raise HTTPClientError(f"Не удалось загрузить {url}: {exc}") from exc

            # Retry-попытки — предупреждение, а не ошибка
            logger.warning(
                "Ошибка при попытке %d/%d загрузки %s: %s. Ожидание %.1fс...",
                attempt,
                max_retries,
                url,
                exc,
                current_delay,
            )

            # Ожидаем перед следующей попыткой
            await asyncio.sleep(current_delay)

            # Увеличиваем задержку для следующей попытки (экспоненциальный backoff)
            current_delay *= backoff_factor

    # Это не должно быть достигнуто, но на всякий случай
    raise HTTPClientError(f"Неожиданная ошибка при загрузке {url}")
