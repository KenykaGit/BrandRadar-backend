"""
Роутер для систем коллекторов новостей.
Предоставляет изолированные эндпоинты для парсинга новостей из разных источников,
а также эндпоинт ручного запуска коллектора для конкретного источника из БД.
Все эндпоинты требуют аутентификацию.
"""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from core.dependencies import get_current_user, get_db_session
from models.brands import Brand
from repositories.source import SourceRepository
from schemas.collector import (
    CollectorLastRunItem,
    CollectorLastRunResponse,
    CollectorResponse,
    CollectorRunBrandResult,
    CollectorRunResponse,
)
from services.collector.rss import collect_rss_news
from services.collector.telegram import collect_telegram_news
from services.collector.web import collect_web_news
from services.pipeline import collect_from_source, run_pipeline

logger = logging.getLogger(__name__)

# Аутентификация требуется для всех эндпоинтов коллектора
router = APIRouter(prefix="/collector", tags=["collector"], dependencies=[Depends(get_current_user)])


@router.get("/web", response_model=CollectorResponse)
async def get_web_news() -> CollectorResponse:
    """
    Получает новости из веб-источника (HTML парсинг).

    Эндпоинт требует аутентификацию.
    Сервис interno обрабатывает все ошибки и возвращает CollectorResponse
    с полем error, содержащим описание проблемы.

    Returns:
        CollectorResponse: Ответ с новостями или описанием ошибки.
    """
    logger.info("Запрос к эндпоинту /collector/web")
    collector_response = await collect_web_news()
    return collector_response


@router.get("/rss", response_model=CollectorResponse)
async def get_rss_news(
    url: str | None = Query(
        default=None,
        description="URL RSS-ленты (если не указан, используется значение из RSS_SOURCE_URL)",
    ),
) -> CollectorResponse:
    """
    Получает новости из RSS-источника (XML парсинг).

    Эндпоинт требует аутентификацию.
    Сервис interno обрабатывает все ошибки и возвращает CollectorResponse
    с полем error, содержащим описание проблемы.

    Returns:
        CollectorResponse: Ответ с новостями или описанием ошибки.
    """
    logger.info("Запрос к эндпоинту /collector/rss")
    collector_response = await collect_rss_news(url=url)
    return collector_response


@router.get("/telegram", response_model=CollectorResponse)
async def get_telegram_news(channel: str) -> CollectorResponse:
    """
    Получает новости из указанного Telegram-канала через MTProto API (Telethon).

    Эндпоинт предназначен для ручного тестирования парсера конкретного канала.
    В продакшен-пайплайне каналы задаются через Source.config["channel"] в БД
    и обходятся автоматически планировщиком.

    Query-параметры:
        channel: username (без @) или числовой ID канала (например: -1001234567890)

    Returns:
        CollectorResponse: Ответ с новостями или описанием ошибки.
    """
    logger.info(f"Запрос к эндпоинту /collector/telegram?channel={channel}")
    collector_response = await collect_telegram_news(channel=channel)
    return collector_response


@router.get("/last-run", response_model=CollectorLastRunResponse)
async def get_collectors_last_run(
    session: AsyncSession = Depends(db.get_session),
) -> CollectorLastRunResponse:
    """
    Возвращает последнее время работы всех коллекторов (источников данных).

    Для каждого источника возвращает:
    - last_fetched_at — время последнего успешного сбора данных;
    - collector_status — текущий статус коллектора;
    - error_message — описание ошибки, если последний запуск завершился неудачей.

    Если коллектор ещё ни разу не запускался, last_fetched_at будет null.

    Эндпоинт требует аутентификацию.
    """
    logger.info("Запрос к эндпоинту /collector/last-run")

    repo = SourceRepository(session)
    # Получаем все источники без ограничения по проекту — общая картина системы
    sources = await repo.list_all(limit=1000)

    collectors = [
        CollectorLastRunItem(
            source_id=source.id,
            name=source.name,
            source_type=source.source_type.value,
            is_enabled=source.is_enabled,
            collector_status=source.collector_status.value,
            last_fetched_at=source.last_fetched_at,
            error_message=source.error_message,
        )
        for source in sources
    ]

    return CollectorLastRunResponse(collectors=collectors, total=len(collectors))


@router.post("/run/{source_id}", response_model=CollectorRunResponse)
async def run_collector(
    source_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> CollectorRunResponse:
    """
    Запускает полный пайплайн сбора данных для конкретного источника.

    Алгоритм:
      1. Однократный HTTP-запрос к источнику (RSS/Telegram/Web).
      2. Для каждого бренда проекта — фильтрация, дедупликация, ML-анализ,
         сохранение упоминаний в БД.

    HTTP-запрос к источнику выполняется ровно один раз, независимо от числа
    брендов в проекте (аналогично работе планировщика).

    Path-параметры:
        source_id: UUID источника из реестра источников данных.

    Returns:
        CollectorRunResponse: результат сбора со статистикой по каждому бренду.

    Raises:
        404: Источник с указанным source_id не найден.
        422: source_id не является валидным UUID.
    """
    logger.info("Ручной запуск коллектора для source_id=%s", source_id)

    # Получаем ML-клиент из состояния приложения (shared singleton)
    from services.ml_client import MLClient
    ml_client: MLClient | None = getattr(request.app.state, "ml_client", None)

    source_repo = SourceRepository(session)
    source = await source_repo.get_by_id(source_id)

    if source is None:
        raise HTTPException(
            status_code=404,
            detail={"message": f"Источник {source_id} не найден"},
        )

    # Шаг 1: однократный сбор данных из источника.
    # collect_from_source устанавливает статус RUNNING → IDLE/ERROR и обновляет last_fetched_at.
    # Возвращает None только при неизвестном типе источника или критической ошибке.
    collector_response = await collect_from_source(source, source_repo)
    await session.commit()

    if collector_response is None:
        # Статус ERROR уже проставлен внутри collect_from_source.
        refreshed = await source_repo.get_by_id(source_id)
        error_text = (refreshed.error_message if refreshed else None) or "Неизвестная ошибка коллектора"
        return CollectorRunResponse(
            source_id=source_id,
            source_type=source.source_type.value,
            collected=0,
            brands=[],
            total_new=0,
            error=error_text,
        )

    # Шаг 2: загружаем все бренды проекта-источника.
    # Используем ту же сессию — она уже содержит актуальное состояние источника.
    brands_result = await session.execute(
        select(Brand).where(Brand.project_id == source.project_id)
    )
    brands = brands_result.scalars().all()

    if not brands:
        logger.info(
            "Коллектор source_id=%s: нет брендов в проекте project_id=%s",
            source_id,
            source.project_id,
        )
        return CollectorRunResponse(
            source_id=source_id,
            source_type=source.source_type.value,
            collected=len(collector_response.items),
            brands=[],
            total_new=0,
            error=collector_response.error,
        )

    # Шаг 3: запускаем пайплайн для каждого бренда в изолированной транзакции.
    # Каждый pipeline — своя сессия: ошибка одного не откатывает другие.
    brand_results: list[CollectorRunBrandResult] = []
    total_new = 0

    for brand in brands:
        try:
            async with db.async_session_maker() as pipeline_session:
                result = await run_pipeline(
                    source_id=source_id,
                    brand_id=brand.id,
                    session=pipeline_session,
                    ml_client=ml_client,
                    # Передаём уже собранные данные — HTTP-запрос не повторяется
                    collector_response=collector_response,
                )
                await pipeline_session.commit()

            brand_results.append(
                CollectorRunBrandResult(
                    brand_id=brand.id,
                    new=result.new,
                    ml_processed=result.ml_processed,
                    errors=result.errors,
                )
            )
            total_new += result.new

        except Exception:
            logger.exception(
                "Коллектор source_id=%s: ошибка пайплайна для brand_id=%s",
                source_id,
                brand.id,
            )
            brand_results.append(
                CollectorRunBrandResult(
                    brand_id=brand.id,
                    new=0,
                    ml_processed=0,
                    errors=["Необработанная ошибка пайплайна"],
                )
            )

    return CollectorRunResponse(
        source_id=source_id,
        source_type=source.source_type.value,
        collected=len(collector_response.items),
        brands=brand_results,
        total_new=total_new,
        error=collector_response.error,
    )
