"""Онлайн-кластеризация упоминаний по эмбеддингам через pgvector."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from models.mentions import Mention, MentionCluster

logger = logging.getLogger(__name__)

# Порог косинусного сходства: >= значит "тот же инфоповод"
SIMILARITY_THRESHOLD = 0.72


def _vec_str(v: list) -> str:
    """Форматирует список float в строку pgvector-формата '[x,y,...]'."""
    return "[" + ",".join(str(float(x)) for x in v) + "]"


async def assign_cluster(
    mention_id: uuid.UUID,
    project_id: uuid.UUID,
    embedding: list[float],
    session: AsyncSession,
) -> uuid.UUID | None:
    """Назначает упоминанию существующий кластер или создаёт новый.

    Оптимизация: вместо 3 последовательных запросов (поиск кластера → distance →
    mention_count) выполняется 1 запрос, возвращающий id, centroid, mention_count
    и косинусное расстояние одновременно.

    Возвращает cluster_id.
    """
    now = datetime.now(timezone.utc)
    embedding_str = _vec_str(embedding)

    # Единственный запрос: ближайший кластер с расстоянием и mention_count.
    # Оператор <=> — cosine distance (0 = идентичные, 2 = противоположные).
    # 1 - distance = cosine similarity.
    nearest_stmt = text("""
        SELECT
            id,
            centroid::text,
            mention_count,
            1.0 - (centroid <=> :embedding ::vector) AS similarity
        FROM mention_clusters
        WHERE project_id = :project_id ::uuid
          AND centroid IS NOT NULL
        ORDER BY centroid <=> :embedding ::vector
        LIMIT 1
    """).bindparams(
        embedding=embedding_str,
        project_id=str(project_id),
    )

    result = await session.execute(nearest_stmt)
    row = result.first()

    cluster_id: uuid.UUID | None = None

    if row is not None:
        candidate_id, centroid_text, mention_count, similarity = row

        if float(similarity) >= SIMILARITY_THRESHOLD:
            cluster_id = candidate_id

            # Парсим centroid из text-формата pgvector: '[x,y,...]'
            centroid = [float(x) for x in centroid_text.strip("[]").split(",")]

            # Инкрементальный пересчёт центроида: new_c = (old_c * n + e) / (n + 1)
            n = mention_count + 1
            new_centroid = [(c * mention_count + e) / n for c, e in zip(centroid, embedding)]

            await session.execute(
                update(MentionCluster)
                .where(MentionCluster.id == cluster_id)
                .values(
                    mention_count=n,
                    last_seen_at=now,
                    centroid=new_centroid,
                )
            )
            logger.debug(
                "Упоминание %s → кластер %s (similarity=%.3f)",
                mention_id,
                cluster_id,
                float(similarity),
            )

    if cluster_id is None:
        # Подходящего кластера нет — создаём новый
        cluster = MentionCluster(
            project_id=project_id,
            mention_count=1,
            first_seen_at=now,
            last_seen_at=now,
            centroid=embedding,
        )
        session.add(cluster)
        await session.flush()
        cluster_id = cluster.id
        logger.debug("Создан новый кластер %s для упоминания %s", cluster_id, mention_id)

    # Привязываем упоминание к кластеру и сохраняем embedding
    await session.execute(
        update(Mention).where(Mention.id == mention_id).values(cluster_id=cluster_id, embedding=embedding)
    )

    return cluster_id
