"""Фоновый планировщик автоматического сбора упоминаний.

Каждые PIPELINE_INTERVAL_MINUTES минут запускает pipeline для всех пар
(source, brand) в рамках одного проекта — источник обрабатывается только
для брендов своего проекта.

Ключевой принцип: HTTP-запрос к источнику делается ровно ОДИН РАЗ на источник
(через collect_from_source), а результат передаётся в run_pipeline для каждого
бренда. Это устраняет многократный парсинг одного источника при наличии
нескольких брендов в проекте.

Источники с is_enabled=False пропускаются.

Изоляция транзакций: каждый pipeline запускается в собственной сессии БД.
Ошибка одного pipeline не откатывает изменения успешно завершившихся.

После каждого прогона сбора данных запускается переобработка упоминаний,
у которых relevance_label IS NULL (ML-сервис был недоступен в момент сбора).
Это гарантирует, что все упоминания рано или поздно получат ML-метки и
корректно отображаaются в аналитике.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timezone

from decouple import config
from sqlalchemy import select, update

from models.brands import Brand
from models.mentions import Mention, Sentiment
from models.sources import CollectorStatus, Source
from repositories.source import SourceRepository
from services.clusterer import assign_cluster
from services.pipeline import collect_from_source, run_pipeline

logger = logging.getLogger(__name__)

PIPELINE_INTERVAL_MINUTES = config("PIPELINE_INTERVAL_MINUTES", default=1, cast=int)

# Максимальное количество необработанных упоминаний за один прогон переобработки.
# Ограничение защищает от перегрузки ML API при большом накопленном долге.
# После следующего цикла будет обработан следующий батч.
_REPROCESS_BATCH_SIZE: int = config("REPROCESS_BATCH_SIZE", default=50, cast=int)

# Максимальное время одного прогона всех пайплайнов (секунды).
# Защищает от бесконечного зависания при сетевых проблемах.
_MAX_RUN_SECONDS: int = 600


async def _reprocess_unprocessed_mentions(ml_client) -> None:
    """Переобрабатывает упоминания без ML-меток (relevance_label IS NULL).

    Вызывается после каждого прогона сбора данных. Обрабатывает не более
    _REPROCESS_BATCH_SIZE записей за один вызов, чтобы не блокировать
    следующий цикл сбора данных при большом накопленном долге.

    Упоминания попадают сюда, если ML-сервис был недоступен в момент их
    первоначальной обработки в run_pipeline(). Без этого шага они не
    отображаются в аналитике тональности (/analytics/sentiment).
    """
    if ml_client is None:
        # ML-клиент не инициализирован — переобработка невозможна
        return

    from core.database import db

    async with db.async_session_maker() as session:
        # Берём батч не-дубликатов без relevance_label упорядоченно по дате —
        # обрабатываем в хронологическом порядке (старые сначала)
        stmt = (
            select(Mention)
            .where(
                Mention.is_duplicate.is_(False),
                Mention.relevance_label.is_(None),
            )
            .order_by(Mention.published_at.asc())
            .limit(_REPROCESS_BATCH_SIZE)
        )
        result = await session.execute(stmt)
        mentions = result.scalars().all()

        if not mentions:
            return

        logger.info(
            "Scheduler: переобработка %d упоминаний без ML-меток",
            len(mentions),
        )

        # Загружаем project_id для всех уникальных source_id одним запросом —
        # это устраняет N+1: без этого для каждого упоминания делался бы
        # отдельный SELECT source.project_id WHERE source.id = ?
        unique_source_ids = list({m.source_id for m in mentions})
        source_project_result = await session.execute(
            select(Source.id, Source.project_id).where(Source.id.in_(unique_source_ids))
        )
        source_project_map: dict = {row[0]: row[1] for row in source_project_result.all()}

        processed_ok = 0
        processed_fail = 0

        for mention in mentions:
            try:
                title = mention.title or ""
                text = mention.text or ""

                prediction = await ml_client.predict(title=title, text=text)
                if prediction is None:
                    logger.warning(
                        "Scheduler: ML /predict недоступен для mention_id=%s",
                        mention.id,
                    )
                    processed_fail += 1
                    # Если ML API упал — прерываем весь батч, незачем стучаться
                    # к недоступному сервису снова для каждого упоминания
                    break

                sentiment: Sentiment | None = None
                if prediction.sentiment_label is not None:
                    try:
                        sentiment = Sentiment(prediction.sentiment_label)
                    except ValueError:
                        logger.warning(
                            "Scheduler: неизвестный sentiment_label='%s' для mention_id=%s",
                            prediction.sentiment_label,
                            mention.id,
                        )

                # Обновляем ML-поля одним UPDATE без загрузки всего объекта
                await session.execute(
                    update(Mention)
                    .where(Mention.id == mention.id)
                    .values(
                        relevance_label=prediction.relevance_label,
                        relevance_score=prediction.relevance_score,
                        sentiment_label=sentiment,
                        sentiment_score=prediction.sentiment_score,
                        ml_metadata={
                            "is_uncertain": prediction.is_uncertain,
                            "top_features": prediction.top_features or [],
                            "source": "scheduler_reprocess",
                            "processed_at": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                )

                # Кластеризация только для релевантных упоминаний.
                # project_id берём из уже загруженного словаря — без дополнительных SELECT.
                if prediction.relevance_label in ("relevant", "uncertain"):
                    embedding = await ml_client.embed(title=title, text=text)
                    if embedding is not None:
                        project_id = source_project_map.get(mention.source_id)
                        if project_id is not None:
                            await assign_cluster(mention.id, project_id, embedding, session)

                processed_ok += 1

            except Exception:
                logger.exception(
                    "Scheduler: ошибка при переобработке mention_id=%s",
                    mention.id,
                )
                processed_fail += 1

        await session.commit()

    logger.info(
        "Scheduler: переобработка завершена — успешно=%d, ошибок=%d",
        processed_ok,
        processed_fail,
    )


async def _run_all_pipelines(ml_client) -> None:
    """Запускает pipeline для всех активных пар (source, brand) в рамках проекта.

    Порядок выполнения:
      1. Загружаем список источников и брендов в короткоживущей read-сессии.
      2. Для каждого источника — однократный сбор данных (collect_from_source)
         в собственной изолированной сессии.
      3. Для каждой пары (source, brand) — run_pipeline с уже собранными данными
         в собственной изолированной сессии.

    HTTP-запрос к источнику выполняется ровно один раз на источник, независимо
    от количества брендов в проекте. Это устраняет многократный парсинг.

    Источники выбираются в отдельной read-only сессии, которая закрывается
    до запуска пайплайнов — не удерживаем соединение на всё время обхода
    (потенциально сотни секунд).
    """
    from core.database import db

    # Загружаем lists source/brand в отдельной короткоживущей read-сессии
    async with db.async_session_maker() as read_session:
        sources_result = await read_session.execute(
            select(Source).where(
                Source.is_enabled.is_(True),
                Source.collector_status != CollectorStatus.RUNNING,
            )
        )
        sources = sources_result.scalars().all()

        brands_result = await read_session.execute(select(Brand))
        brands = brands_result.scalars().all()

    if not sources or not brands:
        logger.debug("Scheduler: нет активных источников или брендов, пропускаем")
        return

    # Группируем бренды по project_id для O(1) доступа при итерации источников
    brands_by_project: dict[object, list[Brand]] = defaultdict(list)
    for brand in brands:
        brands_by_project[brand.project_id].append(brand)

    logger.info(
        "Scheduler: запуск pipeline для %d источников",
        len(sources),
    )

    total_new = 0
    for source in sources:
        # Берём только бренды своего проекта — не смешиваем данные между проектами
        project_brands = brands_by_project.get(source.project_id, [])
        if not project_brands:
            logger.debug(
                "Scheduler: источник source=%s (project=%s) — "
                "нет брендов в проекте, пропускаем",
                source.id,
                source.project_id,
            )
            continue

        # Шаг 1: однократный сбор данных из источника в собственной сессии.
        # Статус RUNNING → IDLE/ERROR и last_fetched_at обновляются здесь,
        # а не внутри каждого brand-пайплайна.
        collector_response = None
        try:
            async with db.async_session_maker() as collect_session:
                source_repo = SourceRepository(collect_session)
                collector_response = await collect_from_source(source, source_repo)
                await collect_session.commit()
        except Exception:
            logger.exception(
                "Scheduler: ошибка при сборе данных source=%s", source.id
            )
            # При ошибке сбора пропускаем все бренды этого источника
            continue

        if collector_response is None:
            # collect_from_source вернул None при неизвестном типе источника
            # или ошибке сети — диагностика уже залогирована внутри
            logger.warning(
                "Scheduler: source=%s вернул пустой ответ — пропускаем бренды",
                source.id,
            )
            continue

        # Шаг 2: обработка собранных данных для каждого бренда проекта.
        # Каждый pipeline — своя транзакция. При исключении сессия откатится
        # автоматически при выходе из async with, не задев остальные.
        for brand in project_brands:
            try:
                async with db.async_session_maker() as pipeline_session:
                    result = await run_pipeline(
                        source_id=source.id,
                        brand_id=brand.id,
                        session=pipeline_session,
                        ml_client=ml_client,
                        # Передаём уже собранные данные — HTTP-запрос не повторяется
                        collector_response=collector_response,
                    )
                    await pipeline_session.commit()

                total_new += result.new
                if result.errors:
                    logger.warning(
                        "Scheduler: ошибки source=%s brand=%s: %s",
                        source.id,
                        brand.id,
                        result.errors,
                    )
            except Exception:
                logger.exception(
                    "Scheduler: необработанная ошибка source=%s brand=%s",
                    source.id,
                    brand.id,
                )

    logger.info("Scheduler: завершено, новых упоминаний: %d", total_new)


async def scheduler_loop(app) -> None:
    """Бесконечный цикл планировщика. Запускается как asyncio-задача в lifespan.

    Каждую итерацию выполняет два шага:
      1. _run_all_pipelines — сбор новых упоминаний из всех активных источников.
      2. _reprocess_unprocessed_mentions — ML-обработка накопившихся упоминаний
         без relevance_label (ML API был недоступен при первичном сборе).

    Оба шага ограничены общим таймаутом _MAX_RUN_SECONDS.
    """
    interval = PIPELINE_INTERVAL_MINUTES * 60
    logger.info("Scheduler: старт, интервал %d мин", PIPELINE_INTERVAL_MINUTES)

    while True:
        ml_client = getattr(app.state, "ml_client", None)
        try:
            # Ограничиваем время одного прогона, чтобы зависшие запросы
            # не блокировали следующий цикл
            await asyncio.wait_for(
                _run_all_pipelines(ml_client),
                timeout=_MAX_RUN_SECONDS,
            )
        except asyncio.TimeoutError:
            logger.error(
                "Scheduler: превышен таймаут %d сек при выполнении цикла",
                _MAX_RUN_SECONDS,
            )
        except Exception:
            logger.exception("Scheduler: ошибка при выполнении цикла")

        # Переобработка упоминаний без ML-меток выполняется независимо от результата
        # сбора данных — даже если _run_all_pipelines упал, переобработка продолжается.
        # Каждый вызов обрабатывает батч _REPROCESS_BATCH_SIZE записей.
        try:
            await _reprocess_unprocessed_mentions(ml_client)
        except Exception:
            logger.exception("Scheduler: ошибка при переобработке упоминаний без ML-меток")

        await asyncio.sleep(interval)
