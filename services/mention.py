from __future__ import annotations

import uuid
from datetime import datetime
from typing import Sequence

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from models import Mention
from models.mentions import Sentiment
from repositories import BrandRepository, MentionRepository, SourceRepository
from repositories.mention import SimilarMentionDict
from schemas import MentionCreate, MentionUpdate


class MentionService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = MentionRepository(session)
        self._brands = BrandRepository(session)
        self._sources = SourceRepository(session)

    async def _require_brand(self, brand_id: uuid.UUID) -> None:
        if await self._brands.get_by_id(brand_id) is None:
            raise HTTPException(404, detail={"message": "Бренд не найден"})

    async def _require_source(self, source_id: uuid.UUID) -> None:
        if await self._sources.get_by_id(source_id) is None:
            raise HTTPException(404, detail={"message": "Источник не найден"})

    async def ingest(self, data: MentionCreate) -> tuple[Mention, bool]:
        """Создаёт упоминание, если оно ещё не существует. Возвращает (mention, created)."""
        await self._require_brand(data.brand_id)
        await self._require_source(data.source_id)
        return await self.repo.create_if_not_exists(**data.model_dump())

    async def get(self, mention_id: uuid.UUID) -> Mention | None:
        return await self.repo.get_by_id(mention_id)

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
        return await self.repo.list_feed(
            brand_id,
            sentiment=sentiment,
            relevant_only=relevant_only,
            exclude_duplicates=exclude_duplicates,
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

    async def count_in_window(
        self,
        brand_id: uuid.UUID,
        window_start: datetime,
        *,
        sentiment: Sentiment | None = None,
    ) -> int:
        return await self.repo.count_in_window(brand_id, window_start, sentiment=sentiment)

    async def update_ml_fields(
        self,
        mention_id: uuid.UUID,
        data: MentionUpdate,
    ) -> Mention | None:
        return await self.repo.update_ml_fields(
            mention_id,
            relevance_label=data.relevance_label,
            relevance_score=data.relevance_score,
            sentiment_label=data.sentiment_label,
            sentiment_score=data.sentiment_score,
            cluster_id=data.cluster_id,
            ml_metadata=data.ml_metadata,
        )

    async def mark_as_duplicate(self, mention_id: uuid.UUID) -> Mention | None:
        return await self.repo.mark_as_duplicate(mention_id)

    async def mark_as_read(self, mention_id: uuid.UUID, *, is_read: bool = True) -> Mention | None:
        return await self.repo.mark_as_read(mention_id, is_read=is_read)

    async def find_duplicates_by_fingerprint(
        self,
        brand_id: uuid.UUID,
        fingerprint: str,
        *,
        exclude_id: uuid.UUID | None = None,
    ) -> Sequence[Mention]:
        return await self.repo.find_duplicates_by_fingerprint(
            brand_id,
            fingerprint,
            exclude_id=exclude_id,
        )

    async def delete(self, mention_id: uuid.UUID) -> bool:
        return await self.repo.delete_by_id(mention_id)

    async def get_similar(
        self,
        mention_id: uuid.UUID,
        *,
        limit: int | None = None,
    ) -> list[SimilarMentionDict] | None:
        """Возвращает упоминания, похожие на данное, или None если mention не найден.

        Включает два типа схожести:
          - дубликаты (одинаковый fingerprint);
          - соседи по семантическому кластеру (одинаковый cluster_id).

        Возвращает None (а не пустой список) если исходное упоминание отсутствует —
        это позволяет роутеру вернуть 404 без дополнительного запроса к БД.
        Делегирует все SQL-запросы в MentionRepository.find_similar().
        """
        return await self.repo.find_similar(mention_id, limit=limit)

    async def apply_feedback(
        self,
        mention_id: uuid.UUID,
        *,
        sentiment_label: "Sentiment | None" = None,
        relevance_label: str | None = None,
    ) -> "Mention | None":
        """Применяет пользовательский фидбек к ML-полям упоминания.

        Возвращает обновлённое упоминание или None если оно не найдено.
        Транзакция — на стороне сессии (get_session коммитит автоматически).
        """
        mention = await self.repo.get_by_id(mention_id)
        if mention is None:
            return None
        if sentiment_label is not None:
            mention.sentiment_label = sentiment_label
        if relevance_label is not None:
            mention.relevance_label = relevance_label
        await self.repo.session.flush()
        await self.repo.session.refresh(mention)
        return mention
