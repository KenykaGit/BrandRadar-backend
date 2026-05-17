from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Sequence, TypedDict

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.orm import selectinload

from models import Mention, MentionCluster, Sentiment
from models.sources import Source
from repositories.base import BaseRepository


class DupSource(TypedDict):
    name: str
    url: str | None


class SimilarMentionDict(TypedDict):
    """Словарная форма данных похожего упоминания.

    Поля зеркалят schemas.mention.SimilarMention — при изменении одного
    необходимо обновить оба. Используется внутри репозитория;
    в роутере преобразуется в SimilarMention через SimilarMention(**row).
    """

    id: uuid.UUID
    title: str | None
    text: str
    url: str | None
    published_at: datetime
    source_name: str
    sentiment_label: str | None
    relevance_score: float | None
    relation: Literal["duplicate", "cluster"]


class MentionWithDuplicates(TypedDict):
    mention: Mention
    duplicate_count: int
    similar_count: int
    duplicate_sources: list[DupSource]


class MentionRepository(BaseRepository[Mention]):
    model = Mention

    async def create_if_not_exists(self, **kwargs: Any) -> tuple[Mention, bool]:
        """
        Вставка с дедупликацией по (source_id, external_id).
        Возвращает (mention, created).
        """
        source_id = kwargs["source_id"]
        external_id = kwargs["external_id"]

        stmt = select(Mention).where(
            Mention.source_id == source_id,
            Mention.external_id == external_id,
        )
        result = await self.session.execute(stmt)
        existing = result.scalar_one_or_none()
        if existing is not None:
            return existing, False

        mention = await self.create(**kwargs)
        return mention, True

    async def find_duplicates_by_fingerprint(
        self,
        brand_id: uuid.UUID,
        fingerprint: str,
        *,
        exclude_id: uuid.UUID | None = None,
    ) -> Sequence[Mention]:
        """Поиск дубликатов по content fingerprint в рамках бренда."""
        stmt = select(Mention).where(
            Mention.brand_id == brand_id,
            Mention.fingerprint == fingerprint,
            Mention.is_duplicate.is_(False),
        )
        if exclude_id is not None:
            stmt = stmt.where(Mention.id != exclude_id)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def list_feed(
        self,
        brand_id: uuid.UUID,
        *,
        sentiment: Sentiment | None = None,
        relevant_only: bool = False,
        exclude_duplicates: bool = True,
        hide_read: bool = False,
        source_type: str | None = None,
        q: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        order_by: str = "published_at",
        sort_order: str = "desc",
        offset: int = 0,
        limit: int = 50,
    ) -> Sequence[Mention]:
        """Лента упоминаний с фильтрами для оператора."""
        stmt = select(Mention).where(Mention.brand_id == brand_id)

        if exclude_duplicates:
            stmt = stmt.where(Mention.is_duplicate.is_(False))
        if hide_read:
            stmt = stmt.where(Mention.is_read.is_(False))
        if sentiment is not None:
            stmt = stmt.where(Mention.sentiment_label == sentiment)
        if relevant_only:
            stmt = stmt.where(Mention.relevance_label == "relevant")
        if source_type is not None:
            stmt = stmt.join(Source, Mention.source_id == Source.id).where(Source.source_type == source_type)
        if q is not None:
            pattern = f"%{q}%"
            stmt = stmt.where(or_(Mention.title.ilike(pattern), Mention.text.ilike(pattern)))
        if date_from is not None:
            stmt = stmt.where(Mention.published_at >= date_from)
        if date_to is not None:
            stmt = stmt.where(Mention.published_at < date_to)

        if order_by == "relevance_score":
            col = Mention.relevance_score
            stmt = stmt.order_by(col.asc().nulls_last() if sort_order == "asc" else col.desc().nulls_last())
        else:
            col = Mention.published_at
            stmt = stmt.order_by(col.asc() if sort_order == "asc" else col.desc())

        stmt = stmt.offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def list_feed_with_duplicates(
        self,
        brand_id: uuid.UUID,
        *,
        sentiment: "Sentiment | None" = None,
        relevant_only: bool = False,
        hide_read: bool = False,
        source_type: str | None = None,
        q: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        order_by: str = "published_at",
        sort_order: str = "desc",
        offset: int = 0,
        limit: int = 50,
    ) -> list[MentionWithDuplicates]:
        """Лента оригиналов с кол-вом и источниками дубликатов."""
        mentions = await self.list_feed(
            brand_id,
            sentiment=sentiment,
            relevant_only=relevant_only,
            exclude_duplicates=True,
            hide_read=hide_read,
            source_type=source_type,
            q=q,
            date_from=date_from,
            date_to=date_to,
            order_by=order_by,
            sort_order=sort_order,
            offset=offset,
            limit=limit,
        )

        if not mentions:
            return []

        # Fingerprints оригиналов
        fingerprints = [m.fingerprint for m in mentions if m.fingerprint]

        cluster_ids = [m.cluster_id for m in mentions if m.cluster_id is not None]

        # Загружаем все дубликаты одним запросом: fingerprint, имя источника, url упоминания
        dup_rows: list[tuple[str, str, str | None]] = []
        if fingerprints:
            # Карта fingerprint → source_id оригинала (для фильтрации дубликатов из того же источника)
            fp_source_map: dict[str, uuid.UUID] = {m.fingerprint: m.source_id for m in mentions if m.fingerprint}
            dup_stmt = (
                select(Mention.fingerprint, Source.name, Mention.url, Mention.source_id)
                .join(Source, Mention.source_id == Source.id)
                .where(
                    Mention.brand_id == brand_id,
                    Mention.is_duplicate.is_(True),
                    Mention.fingerprint.in_(fingerprints),
                )
            )
            dup_result = await self.session.execute(dup_stmt)
            dup_rows = [
                (fp, name, url) for fp, name, url, src_id in dup_result.all() if fp_source_map.get(fp) != src_id
            ]

        cluster_count_map: dict[uuid.UUID, int] = {}
        cluster_source_count_map: dict[tuple[uuid.UUID, uuid.UUID], int] = {}
        if cluster_ids:
            cluster_stmt = (
                select(Mention.cluster_id, Mention.source_id, func.count(Mention.id))
                .where(
                    Mention.cluster_id.in_(cluster_ids),
                    Mention.is_duplicate.is_(False),
                )
                .group_by(Mention.cluster_id, Mention.source_id)
            )
            cluster_result = await self.session.execute(cluster_stmt)
            for cluster_id, source_id, count in cluster_result.all():
                if cluster_id is None:
                    continue
                cluster_count_map[cluster_id] = cluster_count_map.get(cluster_id, 0) + count
                cluster_source_count_map[(cluster_id, source_id)] = count

        # Группируем по fingerprint
        from collections import defaultdict

        dup_map: dict[str, list[DupSource]] = defaultdict(list)
        for fp, src_name, dup_url in dup_rows:
            if fp:
                dup_map[fp].append(DupSource(name=src_name, url=dup_url))

        # Дедупликация оригиналов: если два поста имеют одинаковый fingerprint
        # (гонка при параллельной записи) — оставляем только первый (самый ранний),
        # остальные считаем дополнительными дубликатами.
        seen_fingerprints: dict[str, int] = {}  # fingerprint -> index in result
        result: list[MentionWithDuplicates] = []
        for m in mentions:
            fp = m.fingerprint or ""
            srcs = dup_map.get(fp, [])
            cluster_neighbors = 0
            if m.cluster_id is not None:
                same_source = cluster_source_count_map.get((m.cluster_id, m.source_id), 0)
                cluster_neighbors = max(cluster_count_map.get(m.cluster_id, 0) - same_source, 0)
            if fp and fp in seen_fingerprints:
                # Уже есть оригинал с таким fingerprint — добавляем этот как доп. дубликат
                idx = seen_fingerprints[fp]
                existing = result[idx]
                existing["duplicate_count"] += 1
                if existing["mention"].cluster_id != m.cluster_id or m.cluster_id is None:
                    existing["similar_count"] += 1
                continue
            entry = MentionWithDuplicates(
                mention=m,
                duplicate_count=len(srcs),
                similar_count=len(srcs) + cluster_neighbors,
                duplicate_sources=srcs,
            )
            if fp:
                seen_fingerprints[fp] = len(result)
            result.append(entry)
        return result

    async def count_in_window(
        self,
        brand_id: uuid.UUID,
        window_start: datetime,
        *,
        sentiment: Sentiment | None = None,
    ) -> int:
        """Число упоминаний за окно (для spike-детекции)."""
        stmt = select(func.count(Mention.id)).where(
            Mention.brand_id == brand_id,
            Mention.published_at >= window_start,
            Mention.is_duplicate.is_(False),
        )
        if sentiment is not None:
            stmt = stmt.where(Mention.sentiment_label == sentiment)
        result = await self.session.execute(stmt)
        return result.scalar_one()

    async def update_ml_fields(
        self,
        mention_id: uuid.UUID,
        *,
        relevance_label: str | None = None,
        relevance_score: float | None = None,
        sentiment_label: Sentiment | None = None,
        sentiment_score: float | None = None,
        cluster_id: uuid.UUID | None = None,
        ml_metadata: dict | None = None,
    ) -> Mention | None:
        updates: dict[str, Any] = {}
        if relevance_label is not None:
            updates["relevance_label"] = relevance_label
        if relevance_score is not None:
            updates["relevance_score"] = relevance_score
        if sentiment_label is not None:
            updates["sentiment_label"] = sentiment_label
        if sentiment_score is not None:
            updates["sentiment_score"] = sentiment_score
        if cluster_id is not None:
            updates["cluster_id"] = cluster_id
        if ml_metadata is not None:
            updates["ml_metadata"] = ml_metadata
        if not updates:
            return await self.get_by_id(mention_id)
        return await self.update_by_id(mention_id, **updates)

    async def mark_as_duplicate(self, mention_id: uuid.UUID) -> Mention | None:
        return await self.update_by_id(mention_id, is_duplicate=True)

    async def mark_as_read(self, mention_id: uuid.UUID, *, is_read: bool = True) -> Mention | None:
        return await self.update_by_id(mention_id, is_read=is_read)

    async def find_similar(
        self,
        mention_id: uuid.UUID,
        *,
        limit: int | None = None,
    ) -> list[SimilarMentionDict] | None:
        """Возвращает список похожих упоминаний или None если mention не найден.

        Два типа сходства:
          - дубликаты (одинаковый fingerprint в рамках бренда);
          - соседи по семантическому кластеру (одинаковый cluster_id).

        Возвращает None вместо пустого списка при отсутствии исходного упоминания,
        чтобы вызывающий код мог явно различить «не найден» и «нет похожих».
        """
        result = await self.session.execute(select(Mention).where(Mention.id == mention_id))
        mention = result.scalar_one_or_none()
        if mention is None:
            return None

        similar: list[SimilarMentionDict] = []

        # 1. Дубликаты — тот же fingerprint в рамках бренда, из других источников
        if mention.fingerprint:
            dup_stmt = (
                select(Mention, Source.name.label("source_name"))
                .join(Source, Mention.source_id == Source.id)
                .where(
                    Mention.fingerprint == mention.fingerprint,
                    Mention.id != mention_id,
                    Mention.brand_id == mention.brand_id,
                    Mention.source_id != mention.source_id,
                )
            )
            if limit is not None:
                dup_stmt = dup_stmt.limit(limit)

            dup_rows = (await self.session.execute(dup_stmt)).all()
            for row in dup_rows:
                m, src_name = row
                similar.append(
                    SimilarMentionDict(
                        id=m.id,
                        title=m.title,
                        text=m.text,
                        url=m.url,
                        published_at=m.published_at,
                        source_name=src_name,
                        sentiment_label=m.sentiment_label,
                        relevance_score=m.relevance_score,
                        relation="duplicate",
                    )
                )

        # 2. Кластерные соседи — тот же cluster_id, из других источников
        if mention.cluster_id:
            cluster_stmt = (
                select(Mention, Source.name.label("source_name"))
                .join(Source, Mention.source_id == Source.id)
                .where(
                    Mention.cluster_id == mention.cluster_id,
                    Mention.id != mention_id,
                    Mention.is_duplicate.is_(False),
                    Mention.source_id != mention.source_id,
                )
                .order_by(Mention.published_at.desc())
            )
            if limit is not None:
                dup_stmt = dup_stmt.limit(limit)

            cluster_rows = (await self.session.execute(cluster_stmt)).all()
            seen_ids = {s["id"] for s in similar}
            for row in cluster_rows:
                m, src_name = row
                if m.id not in seen_ids:
                    similar.append(
                        SimilarMentionDict(
                            id=m.id,
                            title=m.title,
                            text=m.text,
                            url=m.url,
                            published_at=m.published_at,
                            source_name=src_name,
                            sentiment_label=m.sentiment_label,
                            relevance_score=m.relevance_score,
                            relation="cluster",
                        )
                    )

        return similar[:limit]

    async def get_business_metrics(
        self,
        brand_id: uuid.UUID,
        since: datetime,
        until: datetime,
    ) -> dict:
        """Возвращает словарь с подсчётами для бизнес-метрик за период [since, until).

        Выполняет один SQL-запрос с агрегацией через case()-выражения.
        Фильтрует только не-дубликаты (is_duplicate = False).
        Использует self.session — параметр session убран, чтобы соответствовать
        паттерну Repository: сессия передаётся при создании репозитория,
        а не в каждый метод отдельно.
        """
        stmt = select(
            # Общее количество упоминаний (не дубликаты)
            func.count(Mention.id).label("total"),
            # Количество позитивных
            func.sum(case((Mention.sentiment_label == Sentiment.POSITIVE, 1), else_=0)).label("positive"),
            # Количество нейтральных
            func.sum(case((Mention.sentiment_label == Sentiment.NEUTRAL, 1), else_=0)).label("neutral"),
            # Количество негативных
            func.sum(case((Mention.sentiment_label == Sentiment.NEGATIVE, 1), else_=0)).label("negative"),
            # Кризисные инциденты: NEGATIVE + relevant + relevance_score >= 0.7
            func.sum(
                case(
                    (
                        (Mention.sentiment_label == Sentiment.NEGATIVE)
                        & (Mention.relevance_label == "relevant")
                        & (Mention.relevance_score >= 0.7),
                        1,
                    ),
                    else_=0,
                )
            ).label("crisis"),
        ).where(
            Mention.brand_id == brand_id,
            Mention.published_at >= since,
            Mention.published_at < until,
            Mention.is_duplicate.is_(False),
        )

        result = await self.session.execute(stmt)
        row = result.one()

        return {
            "total": row.total or 0,
            "positive": int(row.positive or 0),
            "neutral": int(row.neutral or 0),
            "negative": int(row.negative or 0),
            "crisis": int(row.crisis or 0),
        }


class MentionClusterRepository(BaseRepository[MentionCluster]):
    model = MentionCluster

    async def list_by_project(
        self,
        project_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> Sequence[MentionCluster]:
        stmt = (
            select(MentionCluster)
            .where(MentionCluster.project_id == project_id)
            .order_by(MentionCluster.last_seen_at.desc().nulls_last())
            .offset(offset)
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def get_with_mentions(
        self,
        cluster_id: uuid.UUID,
    ) -> MentionCluster | None:
        """
        Возвращает кластер с жадной загрузкой всех упоминаний.

        Параметр mention_limit удалён — selectinload загружает все записи,
        ограничение на уровне SQL для relationship требует отдельного подхода.
        """
        stmt = (
            select(MentionCluster).options(selectinload(MentionCluster.mentions)).where(MentionCluster.id == cluster_id)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def increment_count(
        self,
        cluster_id: uuid.UUID,
        *,
        last_seen_at: datetime | None = None,
    ) -> None:
        values: dict[str, Any] = {
            "mention_count": MentionCluster.mention_count + 1,
        }
        if last_seen_at is not None:
            values["last_seen_at"] = last_seen_at
        stmt = update(MentionCluster).where(MentionCluster.id == cluster_id).values(**values)
        await self.session.execute(stmt)
