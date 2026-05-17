"""Пайплайн: коллектор → сохранение в БД → ML-обработка.

Основной принцип разделения ответственности:
  - collect_from_source() — однократный сбор данных из источника (HTTP-запрос,
    парсинг, фильтрация по дате). Устанавливает статус RUNNING на входе,
    IDLE/ERROR на выходе. last_fetched_at обновляется здесь.
  - run_pipeline() — принимает уже собранные данные и обрабатывает их для
    одного конкретного бренда (фильтрация по ключевым словам, дедупликация,
    ML-анализ, кластеризация). Может принять pre-collected данные через
    параметр collector_response, иначе вызывает collect_from_source сам
    (обратная совместимость: например, ручной запуск через API).

Это устраняет многократный HTTP-запрос к источнику при наличии нескольких
брендов в одном проекте: scheduler вызывает collect_from_source один раз,
затем передаёт результат в run_pipeline для каждого бренда.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from models.brands import Brand
from models.events import EventLevel
from models.mentions import Sentiment
from models.sources import CollectorStatus, Source, SourceType
from repositories.event import EventRepository
from repositories.source import SourceRepository
from schemas.collector import CollectorResponse
from schemas.mention import MentionCreate, MentionUpdate
from services.clusterer import assign_cluster
from services.collector.rss import collect_rss_news
from services.collector.telegram import collect_telegram_news
from services.collector.web import collect_web_news
from services.event_logger import log_ml_event
from services.mention import MentionService
from services.ml_client import MLClient
from services.spike_checker import check_spike_alerts

logger = logging.getLogger(__name__)


def _normalize_to_utc(dt: datetime | None) -> datetime | None:
    """Нормализует datetime к UTC.

    Если tzinfo отсутствует — присваивает UTC.
    Если tzinfo присутствует — конвертирует в UTC.
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass
class PipelineResult:
    source_id: uuid.UUID
    collected: int = 0
    new: int = 0
    ml_processed: int = 0
    errors: list[str] = field(default_factory=list)


async def collect_from_source(
    source: Source,
    source_repo: SourceRepository,
) -> CollectorResponse | None:
    """Выполняет однократный сбор данных из источника.

    Устанавливает статус RUNNING на входе. По результату — IDLE или ERROR.
    Обновляет last_fetched_at при успехе.

    Вызывать один раз на источник, независимо от количества брендов в проекте.

    Args:
        source: Объект источника из БД с заполненными config и source_type.
        source_repo: Репозиторий источников для обновления статуса.

    Returns:
        CollectorResponse с отфильтрованными по дате элементами,
        или None при критической ошибке (неизвестный тип источника).
    """
    await source_repo.set_collector_status(source.id, CollectorStatus.RUNNING)

    try:
        if source.source_type == SourceType.RSS:
            # Защита от None: source.config может быть None у старых записей
            raw_response = await collect_rss_news(
                url=(source.config or {}).get("url"),
                since=source.last_fetched_at,
            )

        elif source.source_type == SourceType.TELEGRAM:
            tg_channel = (source.config or {}).get("channel", "").strip()
            if not tg_channel:
                msg = f"Источник {source.id} (TELEGRAM) не содержит config.channel."
                logger.error(msg)
                await source_repo.set_collector_status(source.id, CollectorStatus.ERROR, error_message=msg)
                return None

            # При первом запуске (last_fetched_at is None) пробуем определить
            # стартовую дату по самому позднему уже сохранённому упоминанию.
            # Это позволяет корректно возобновить сбор при добавлении источника,
            # данные которого частично уже попали в БД из другого источника или
            # при повторной регистрации канала. Если упоминаний нет — since=None,
            # и Telegram-коллектор загружает последние _DEFAULT_LIMIT сообщений.
            tg_since = source.last_fetched_at
            if tg_since is None:
                tg_since = await source_repo.get_latest_mention_date(source.id)
                if tg_since is not None:
                    logger.info(
                        "Telegram-источник source=%s: первый запуск, "
                        "начинаем с последнего упоминания в БД (%s)",
                        source.id,
                        tg_since.isoformat(),
                    )

            raw_response = await collect_telegram_news(
                channel=tg_channel,
                since=tg_since,
            )

        elif source.source_type == SourceType.WEB:
            web_url = (source.config or {}).get("url") or None
            raw_response = await collect_web_news(url=web_url)

        else:
            msg = f"Неизвестный тип источника: {source.source_type}"
            logger.error(msg)
            await source_repo.set_collector_status(source.id, CollectorStatus.ERROR, error_message=msg)
            return None

    except Exception as exc:
        msg = str(exc)[:512]
        logger.exception("Ошибка при сборе данных из источника source_id=%s", source.id)
        await source_repo.set_collector_status(source.id, CollectorStatus.ERROR, error_message=msg)
        return None

    # Успешный сбор: обновляем статус и время последнего опроса.
    # Ошибка парсинга внутри коллектора попадёт в raw_response.error, но
    # HTTP-часть прошла успешно, поэтому обновляем last_fetched_at.
    try:
        await source_repo.set_collector_status(
            source.id,
            CollectorStatus.IDLE,
            last_fetched_at=datetime.now(timezone.utc),
        )
    except Exception:
        # Ошибка обновления статуса не должна блокировать дальнейшую обработку
        logger.exception(
            "Ошибка при обновлении статуса источника source_id=%s после сбора",
            source.id,
        )

    return raw_response


async def run_pipeline(
    source_id: uuid.UUID,
    brand_id: uuid.UUID,
    session: AsyncSession,
    ml_client: MLClient | None = None,
    *,
    collector_response: CollectorResponse | None = None,
) -> PipelineResult:
    """Обрабатывает собранные данные для одного бренда.

    Если collector_response не передан — вызывает collect_from_source самостоятельно.
    Это обеспечивает обратную совместимость для ручного запуска через API.

    В scheduler следует передавать pre-collected данные, чтобы HTTP-запрос
    к источнику делался ровно один раз на источник, а не по одному разу на бренд.

    Args:
        source_id: Идентификатор источника.
        brand_id: Идентификатор бренда для фильтрации по ключевым словам.
        session: Сессия БД (транзакция принадлежит вызывающей стороне).
        ml_client: Клиент ML-сервиса; None — ML-шаг пропускается.
        collector_response: Уже собранные данные из источника. Если None —
            источник опрашивается внутри этой функции.
    """
    pipeline_result = PipelineResult(source_id=source_id)
    source_repo = SourceRepository(session)
    event_repo = EventRepository(session)
    mention_svc = MentionService(session)

    brand_row = await session.execute(
        select(Brand)
        .where(Brand.id == brand_id)
        .options(
            selectinload(Brand.keywords),
            selectinload(Brand.exclusions),
            selectinload(Brand.positive_keywords),
        )
    )
    brand = brand_row.scalar_one_or_none()
    keywords = [kw.value.lower() for kw in brand.keywords] if brand else []
    # Стоп-слова: упоминания, содержащие хотя бы одно из них, игнорируются
    exclusions = [ex.value.lower() for ex in brand.exclusions] if brand else []
    # Позитив-слова: упоминания с такими словами явно помечаются как положительные
    positive_keywords = [pk.value.lower() for pk in brand.positive_keywords] if brand else []

    source = await source_repo.get_by_id(source_id)
    if source is None:
        pipeline_result.errors.append(f"Источник {source_id} не найден")
        return pipeline_result

    # Если данные не предоставлены снаружи — собираем самостоятельно.
    # Типичный сценарий: ручной запуск через /pipeline/run API.
    if collector_response is None:
        collector_response = await collect_from_source(source, source_repo)
        if collector_response is None:
            # collect_from_source уже установил статус ERROR
            pipeline_result.errors.append(f"Не удалось собрать данные из источника {source_id}")
            return pipeline_result

    try:
        if collector_response.error:
            pipeline_result.errors.append(collector_response.error)

        pipeline_result.collected = len(collector_response.items)

        for item in collector_response.items:
            text_lower = ((item.title or "") + " " + (item.content or "")).lower()

            # Фильтруем по ключевым словам бренда
            if keywords and not any(kw in text_lower for kw in keywords):
                continue

            # Отбрасываем упоминания, содержащие хотя бы одно слово-исключение
            if exclusions and any(ex in text_lower for ex in exclusions):
                continue

            # Используем дату публикации из источника.
            # Подстановка текущего времени была бы ложью: аналитика и сортировка
            # по дате опирается на published_at — фиктивное время искажает результаты.
            if item.published_at is None:
                logger.warning(
                    "Элемент source_item_id=%s не содержит даты публикации — пропускаем",
                    item.id,
                )
                continue
            pub_at = _normalize_to_utc(item.published_at)

            # Fingerprint: SHA-256 первых 512 символов нормализованного текста
            raw = ((item.title or "") + " " + (item.content or "")).lower().strip()
            fingerprint = hashlib.sha256(raw[:512].encode()).hexdigest()[:64]

            mention_create = MentionCreate(
                brand_id=brand_id,
                source_id=source_id,
                external_id=item.id[:512],
                url=item.url,
                title=item.title,
                text=item.content,
                author=None,
                published_at=pub_at,
                fingerprint=fingerprint,
            )
            # Используем create_if_not_exists напрямую — brand и source уже
            # проверены выше (brand загружен на строке 195-204, source — на 211).
            # Вызов mention_svc.ingest() внутри цикла добавлял 2 SELECT на каждую
            # итерацию (_require_brand + _require_source) — классическая N+1 проблема.
            mention, created = await mention_svc.repo.create_if_not_exists(**mention_create.model_dump())
            if not created:
                # Упоминание уже есть в БД — пропускаем
                continue

            pipeline_result.new += 1

            # Дедупликация: ищем оригинал с тем же fingerprint
            existing = await mention_svc.find_duplicates_by_fingerprint(brand_id, fingerprint, exclude_id=mention.id)
            if existing:
                await mention_svc.mark_as_duplicate(mention.id)
                logger.debug(
                    "Дубликат source_item_id=%s — оригинал id=%s",
                    item.id,
                    existing[0].id,
                )
                continue

            # ML только для не-дубликатов
            if ml_client is not None:
                prediction = await ml_client.predict(title=item.title or "", text=item.content or "")
            else:
                prediction = None

            if prediction is None:
                logger.warning(
                    "ML prediction не выполнен для упоминания source_item_id=%s, " "пропускаем ML-поля",
                    item.id,
                )
                # Логируем сбой ML prediction — категория ML (важное событие)
                await log_ml_event(
                    session,
                    level=EventLevel.WARNING,
                    message="ML prediction недоступен для нового упоминания",
                    project_id=source.project_id,
                    details=f"source_id={source_id}, source_item_id={item.id}",
                    extra={
                        "source_id": str(source_id),
                        "brand_id": str(brand_id),
                        "source_item_id": item.id,
                    },
                )
                continue

            sentiment: Sentiment | None = None
            if prediction.sentiment_label is not None:
                try:
                    sentiment = Sentiment(prediction.sentiment_label)
                except ValueError:
                    logger.warning(
                        "Неизвестный sentiment_label от ML: %s",
                        prediction.sentiment_label,
                    )

            # Позитив-слова перекрывают ML-тональность: если текст упоминания содержит
            # хотя бы одно слово из списка positive_keywords бренда, фиксируем POSITIVE
            # независимо от предсказания модели. Это позволяет явно отмечать новости
            # о наградах, успехах и иных заведомо позитивных событиях.
            positive_override = positive_keywords and any(pk in text_lower for pk in positive_keywords)
            if positive_override:
                logger.debug(
                    "Позитивное ключевое слово найдено в source_item_id=%s — sentiment → POSITIVE",
                    item.id,
                )
                sentiment = Sentiment.POSITIVE

            await mention_svc.update_ml_fields(
                mention.id,
                MentionUpdate(
                    relevance_label=prediction.relevance_label,
                    relevance_score=prediction.relevance_score,
                    sentiment_label=sentiment,
                    sentiment_score=prediction.sentiment_score,
                    ml_metadata={
                        "is_uncertain": prediction.is_uncertain,
                        "top_features": prediction.top_features or [],
                        # Сохраняем признак ручного перекрытия для прозрачности
                        "positive_keyword_override": bool(positive_override),
                    },
                ),
            )
            pipeline_result.ml_processed += 1

            # Кластеризация только для релевантных упоминаний
            if prediction.relevance_label in ("relevant", "uncertain") and brand is not None and ml_client is not None:
                embedding = await ml_client.embed(title=item.title or "", text=item.content or "")
                if embedding is not None:
                    await assign_cluster(mention.id, brand.project_id, embedding, session)

        # Логируем событие только при наличии новых упоминаний или ошибках.
        # Пустые прогоны (собрано=0, новых=0) не записываются в журнал —
        # это снижает шум от источников, которые не публиковали новых материалов.
        if pipeline_result.new > 0 or pipeline_result.errors:
            try:
                await event_repo.log(
                    level=EventLevel.INFO,
                    component="collector",
                    message=(
                        f"Сбор данных из источника {source.name}: "
                        f"новых {pipeline_result.new}, "
                        f"ML-обработано {pipeline_result.ml_processed}"
                    ),
                    project_id=source.project_id,
                    payload={
                        "source_id": str(source_id),
                        "brand_id": str(brand_id),
                        "collected": pipeline_result.collected,
                        "new": pipeline_result.new,
                        "ml_processed": pipeline_result.ml_processed,
                        "errors": pipeline_result.errors,
                    },
                )
            except Exception:
                # Логирование события не должно маскировать успешно выполненный сбор
                logger.exception(
                    "Не удалось записать событие о завершении пайплайна " "для source_id=%s",
                    source_id,
                )

        # Проверяем spike-алерты после сбора
        if pipeline_result.new > 0:
            alerts = await check_spike_alerts(brand_id, session)
            if alerts:
                logger.info(
                    "Создано %d spike-алертов для brand_id=%s",
                    len(alerts),
                    brand_id,
                )

    except Exception as e:
        logger.exception("Ошибка пайплайна для source_id=%s", source_id)
        pipeline_result.errors.append(str(e))

        # Логируем критическую ошибку пайплайна — source.project_id доступен,
        # если источник был успешно получен из БД ранее.
        try:
            await event_repo.log(
                level=EventLevel.ERROR,
                component="collector",
                message=(f"Критическая ошибка пайплайна для источника {source.name}: " f"{str(e)[:256]}"),
                project_id=source.project_id if source is not None else None,
                payload={
                    "source_id": str(source_id),
                    "brand_id": str(brand_id),
                    "error": str(e),
                },
            )
        except Exception:
            # Логирование события не должно маскировать исходную ошибку
            logger.exception(
                "Не удалось записать событие об ошибке пайплайна " "для source_id=%s",
                source_id,
            )

    return pipeline_result
