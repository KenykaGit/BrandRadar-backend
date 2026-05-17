"""Скрипт ML-обработки необработанных упоминаний.

Назначение:
    Запускает ML-инференс (relevance, sentiment, embedding, cluster) для упоминаний,
    у которых поле relevance_label ещё не заполнено. Является идемпотентным —
    повторный запуск не затрагивает уже обработанные записи.

    Используется, когда:
    - ML API был временно недоступен во время сбора данных;
    - накопились упоминания без ML-полей из-за ошибки пайплайна.

Алгоритм:
    1. Выбирает не-дубликатные упоминания с relevance_label IS NULL батчами.
    2. Для каждого вызывает ML API: /predict и /embed.
    3. Обновляет ML-поля и назначает кластер через assign_cluster.

Использование:
    PYTHONPATH=/app python scripts/reprocess_ml.py [--dry-run] [--batch-size N] [--brand-id UUID]

Переменные окружения:
    Те же что и у основного приложения (DB_*, ML_API_URL).
    Подхватываются через python-decouple из .env или окружения.

Флаги:
    --dry-run       Логирует действия без записи в БД.
    --batch-size N  Размер батча (по умолчанию 100).
    --brand-id UUID Обрабатывать только указанный бренд.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from models.mentions import Mention, Sentiment
from models.brands import Brand
from services.clusterer import assign_cluster
from services.ml_client import MLClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)
logger = logging.getLogger("reprocess_ml")

# Метка источника данных в ml_metadata для прослеживаемости
REPROCESS_SOURCE_TAG = "reprocess_ml_script"


async def _get_project_id(brand_id: uuid.UUID, session: AsyncSession) -> uuid.UUID | None:
    """Возвращает project_id для заданного brand_id."""
    result = await session.execute(select(Brand.project_id).where(Brand.id == brand_id))
    return result.scalar_one_or_none()


async def _process_mention(
    mention: Mention,
    ml_client: MLClient,
    session: AsyncSession,
    dry_run: bool,
) -> bool:
    """Запускает ML-предсказание и кластеризацию для одного упоминания.

    Возвращает True если ML-обработка прошла успешно.
    Не трогает упоминания, у которых relevance_label уже заполнен.
    """
    title = mention.title or ""
    text = mention.text or ""

    prediction = await ml_client.predict(title=title, text=text)
    if prediction is None:
        logger.warning("ML /predict недоступен для mention_id=%s", mention.id)
        return False

    sentiment: Sentiment | None = None
    if prediction.sentiment_label is not None:
        try:
            sentiment = Sentiment(prediction.sentiment_label)
        except ValueError:
            logger.warning(
                "Неизвестный sentiment_label='%s' для mention_id=%s",
                prediction.sentiment_label,
                mention.id,
            )

    if dry_run:
        logger.info(
            "[DRY-RUN] mention_id=%s → relevance=%s (%.3f), sentiment=%s",
            mention.id,
            prediction.relevance_label,
            prediction.relevance_score,
            sentiment,
        )
        return True

    # Обновляем ML-поля упоминания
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
                "source": REPROCESS_SOURCE_TAG,
                "processed_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    )

    # Кластеризация только для релевантных и неопределённых упоминаний
    if prediction.relevance_label in ("relevant", "uncertain"):
        embedding = await ml_client.embed(title=title, text=text)
        if embedding is not None:
            project_id = await _get_project_id(mention.brand_id, session)
            if project_id is not None:
                await assign_cluster(mention.id, project_id, embedding, session)
            else:
                logger.warning(
                    "Не найден project_id для brand_id=%s, кластеризация пропущена",
                    mention.brand_id,
                )
        else:
            logger.warning("ML /embed недоступен для mention_id=%s", mention.id)

    return True


async def _run(
    ml_client: MLClient,
    batch_size: int,
    brand_id: uuid.UUID | None,
    dry_run: bool,
) -> None:
    """Основной цикл обработки необработанных упоминаний."""
    total_processed = 0
    total_failed = 0
    offset = 0

    logger.info(
        "Начинаем ML-обработку необработанных упоминаний "
        "(batch_size=%d, brand_id=%s, dry_run=%s)",
        batch_size,
        brand_id,
        dry_run,
    )

    while True:
        # Каждый батч обрабатывается в собственной транзакции:
        # при ошибке откатывается только один батч, а не весь прогресс.
        async with db.async_session_maker() as session:
            # Фильтр: не-дубликаты без ML-предсказания (relevance_label IS NULL)
            stmt = (
                select(Mention)
                .where(
                    Mention.is_duplicate.is_(False),
                    Mention.relevance_label.is_(None),
                )
                .order_by(Mention.published_at.asc())
                .offset(offset)
                .limit(batch_size)
            )
            if brand_id is not None:
                stmt = stmt.where(Mention.brand_id == brand_id)

            result = await session.execute(stmt)
            mentions = result.scalars().all()

            if not mentions:
                break

            logger.info("Батч offset=%d: %d упоминаний", offset, len(mentions))

            batch_ok = 0
            batch_fail = 0

            for mention in mentions:
                try:
                    success = await _process_mention(mention, ml_client, session, dry_run)
                    if success:
                        batch_ok += 1
                    else:
                        batch_fail += 1
                except Exception:
                    logger.exception("Ошибка при обработке mention_id=%s", mention.id)
                    batch_fail += 1

            if not dry_run:
                await session.commit()

            total_processed += batch_ok
            total_failed += batch_fail

            # При dry-run смещаемся вперёд вручную — данные не меняются,
            # поэтому следующий запрос вернул бы те же записи.
            # При реальном запуске обработанные записи исчезают из выборки,
            # offset остаётся 0 — работаем как очередь.
            if dry_run:
                offset += len(mentions)

            logger.info(
                "Батч завершён: успешно=%d, ошибок=%d. Итого обработано=%d",
                batch_ok,
                batch_fail,
                total_processed,
            )

    logger.info(
        "Обработка завершена. Всего: успешно=%d, ошибок=%d",
        total_processed,
        total_failed,
    )


async def main(batch_size: int, brand_id: uuid.UUID | None, dry_run: bool) -> None:
    """Точка входа: инициализирует ML-клиент и запускает цикл обработки."""
    ml_client = MLClient()
    try:
        # Проверяем доступность ML API перед запуском
        if not await ml_client.health():
            logger.error(
                "ML API недоступен. "
                "Убедитесь что сервис запущен и ML_API_URL корректен."
            )
            return

        await _run(ml_client, batch_size, brand_id, dry_run)
    finally:
        await ml_client.close()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="ML-обработка необработанных упоминаний (relevance_label IS NULL)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Логировать действия без записи в БД",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=100,
        metavar="N",
        help="Количество упоминаний в одном батче (по умолчанию 100)",
    )
    parser.add_argument(
        "--brand-id",
        type=str,
        default=None,
        metavar="UUID",
        help="Обрабатывать только упоминания указанного бренда",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()

    parsed_brand_id: uuid.UUID | None = None
    if args.brand_id is not None:
        try:
            parsed_brand_id = uuid.UUID(args.brand_id)
        except ValueError:
            logger.error("Некорректный UUID бренда: %s", args.brand_id)
            raise SystemExit(1)

    asyncio.run(
        main(
            batch_size=args.batch_size,
            brand_id=parsed_brand_id,
            dry_run=args.dry_run,
        )
    )
