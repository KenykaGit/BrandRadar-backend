"""HTTP клиент для ML API — релевантность и тональность упоминаний."""

from __future__ import annotations

import asyncio
import logging

import httpx
from decouple import config
from pydantic import BaseModel

ML_API_URL = config("ML_API_URL", default="http://localhost:8001")
ML_TIMEOUT = 30.0

# Параметры retry для транзиентных сбоев ML API.
# 3 попытки с экспоненциальным backoff: 0.5s → 1s → 2s.
# Итого не более ~3.5 сек ожидания (не считая timeout самого запроса).
_ML_RETRY_COUNT = 3
_ML_RETRY_BASE_DELAY = 0.5

logger = logging.getLogger(__name__)


class MLPrediction(BaseModel):
    relevant: bool
    relevance_label: str
    relevance_score: float
    is_uncertain: bool = False
    sentiment_label: str | None
    sentiment_score: float | None
    top_features: list[dict] = []


class MLClient:
    """
    Долгоживущий HTTP-клиент для ML API.

    Переиспользует одно TCP-соединение на весь жизненный цикл приложения,
    что значительно снижает накладные расходы по сравнению с созданием
    нового клиента на каждый запрос.

    Реализует retry с exponential backoff для транзиентных сбоев (5xx, TransportError).
    Клиентские ошибки (4xx) не ретраятся — они сигнализируют о проблеме в запросе.

    Должен быть создан в lifespan FastAPI и закрыт при завершении.
    """

    def __init__(self, base_url: str = ML_API_URL, timeout: float = ML_TIMEOUT) -> None:
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout)

    async def _post_with_retry(self, url: str, json: dict) -> httpx.Response | None:
        """Выполняет POST-запрос с повторными попытками при транзиентных ошибках.

        Не ретраит:
          - 4xx (клиентские ошибки — проблема в данных запроса)
          - Последнюю попытку при любой ошибке — логирует и возвращает None
        """
        last_exc: Exception | None = None
        for attempt in range(_ML_RETRY_COUNT):
            try:
                response = await self._client.post(url, json=json)
                response.raise_for_status()
                return response
            except httpx.HTTPStatusError as exc:
                # Клиентские ошибки (400-499) не имеет смысла ретраить
                if exc.response.status_code < 500:
                    logger.error(
                        "ML API вернул клиентскую ошибку %s (не ретраим): %s",
                        exc.response.status_code,
                        exc.response.text[:256],
                    )
                    return None
                last_exc = exc
                logger.warning(
                    "ML API вернул 5xx ошибку %s, попытка %d/%d",
                    exc.response.status_code,
                    attempt + 1,
                    _ML_RETRY_COUNT,
                )
            except httpx.TransportError as exc:
                # Сетевые ошибки: timeout, connection refused и т.д.
                last_exc = exc
                logger.warning(
                    "ML API транспортная ошибка (попытка %d/%d): %s",
                    attempt + 1,
                    _ML_RETRY_COUNT,
                    exc,
                )
            except Exception as exc:
                # Прочие ошибки (ошибки парсинга и т.д.) — не ретраим
                logger.warning("ML API неожиданная ошибка: %s", exc)
                return None

            if attempt < _ML_RETRY_COUNT - 1:
                # Exponential backoff: 0.5s, 1s, и т.д.
                delay = _ML_RETRY_BASE_DELAY * (2 ** attempt)
                await asyncio.sleep(delay)

        logger.error(
            "ML API недоступен после %d попыток. Последняя ошибка: %s",
            _ML_RETRY_COUNT,
            last_exc,
        )
        return None

    async def predict(self, title: str, text: str) -> MLPrediction | None:
        """Запрашивает /predict у ML API. Возвращает None если сервис недоступен."""
        response = await self._post_with_retry("/predict", json={"title": title, "text": text})
        if response is None:
            return None
        try:
            return MLPrediction.model_validate(response.json())
        except Exception as exc:
            logger.error("ML API /predict: ошибка парсинга ответа: %s", exc)
            return None

    async def embed(self, title: str, text: str) -> list[float] | None:
        """Запрашивает /embed у ML API. Возвращает None если сервис недоступен."""
        response = await self._post_with_retry("/embed", json={"title": title, "text": text})
        if response is None:
            return None
        try:
            return response.json()["embedding"]
        except Exception as exc:
            logger.error("ML API /embed: ошибка парсинга ответа: %s", exc)
            return None

    async def health(self) -> bool:
        """Лёгкая проверка доступности ML API через GET /health.

        Возвращает True, если сервис ответил HTTP 200.
        Используется при старте приложения — не выполняет инференс,
        не расходует GPU-ресурсы модели.
        """
        try:
            response = await self._client.get("/health")
            return response.status_code == 200
        except Exception as exc:
            logger.warning("ML API /health недоступен: %s", exc)
            return False

    async def close(self) -> None:
        """Закрывает HTTP-соединение. Вызвать при завершении lifespan."""
        await self._client.aclose()
