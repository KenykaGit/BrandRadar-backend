import uuid
from datetime import datetime
from typing import Literal, Sequence

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from core.dependencies import get_current_user
from models.mentions import Sentiment
from models.users import User
from repositories.mention import MentionRepository
from schemas import MentionRead
from schemas.mention import DuplicateSource, SimilarMention
from services import MentionService

# Роутер упоминаний
router = APIRouter(prefix="/mentions", tags=["Упоминания"])


def get_mention_service(
    session: AsyncSession = Depends(db.get_session),
) -> MentionService:
    """Фабрика сервиса упоминаний."""
    return MentionService(session)


@router.get("/{mention_id}", response_model=MentionRead)
async def get_mention(
    mention_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: MentionService = Depends(get_mention_service),
):
    """Получить упоминание по ID."""
    mention = await service.get(mention_id)
    if mention is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Упоминание не найдено"})
    return mention


@router.get("/{mention_id}/similar", response_model=list[SimilarMention])
async def get_similar_mentions(
    mention_id: uuid.UUID,
    # Верхняя граница защищает от ресурс-исчерпывающих запросов (limit=1000000)
    limit: int | None = Query(default=None, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    service: MentionService = Depends(get_mention_service),
):
    """
    Похожие упоминания: дубликаты (тот же fingerprint) + соседи по кластеру.
    Тип связи: relation = 'duplicate' | 'cluster'.
    Логика делегирована MentionService.get_similar().

    get_similar() возвращает None если упоминание не найдено (404),
    пустой список — если найдено, но похожих нет.
    Один обход БД вместо двух (нет предварительного service.get()).
    """
    rows = await service.get_similar(mention_id, limit=limit)
    if rows is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Упоминание не найдено"})
    return [SimilarMention(**row) for row in rows]


class MentionFeedback(BaseModel):
    sentiment_label: Sentiment | None = None
    relevance_label: str | None = None


@router.post("/{mention_id}/read", response_model=MentionRead)
async def mark_mention_as_read(
    mention_id: uuid.UUID,
    is_read: bool = True,
    current_user: User = Depends(get_current_user),
    service: MentionService = Depends(get_mention_service),
):
    """Пометить упоминание как прочитанное (is_read=true) или непрочитанное (is_read=false)."""
    mention = await service.mark_as_read(mention_id, is_read=is_read)
    if mention is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Упоминание не найдено"})
    return mention


@router.patch("/{mention_id}/feedback", response_model=MentionRead)
async def update_mention_feedback(
    mention_id: uuid.UUID,
    body: MentionFeedback,
    current_user: User = Depends(get_current_user),
    service: MentionService = Depends(get_mention_service),
):
    """Применить пользовательский фидбек к ML-полям упоминания.

    Управление транзакцией делегировано сервисному слою —
    commit выполняется в get_session() при выходе из контекста.
    """
    mention = await service.apply_feedback(
        mention_id,
        sentiment_label=body.sentiment_label,
        relevance_label=body.relevance_label,
    )
    if mention is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Упоминание не найдено"})
    return mention


@router.delete("/{mention_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mention(
    mention_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: MentionService = Depends(get_mention_service),
):
    """Удалить упоминание."""
    result = await service.delete(mention_id)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Упоминание не найдено"})


# Вложенный роутер для упоминаний проекта (по брендам)
project_mentions_router = APIRouter(prefix="/projects/{project_id}/mentions", tags=["Упоминания"])


@project_mentions_router.get("/", response_model=Sequence[MentionRead])
async def list_project_mentions(
    project_id: uuid.UUID,
    brand_id: uuid.UUID | None = None,
    sentiment: Sentiment | None = None,
    relevant_only: bool = False,
    exclude_duplicates: bool = True,
    hide_read: bool = True,
    source_type: str | None = None,
    q: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    order_by: Literal["published_at", "relevance_score"] = "published_at",
    sort_order: Literal["asc", "desc"] = "desc",
    offset: int = 0,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    service: MentionService = Depends(get_mention_service),
):
    """
    Получить список упоминаний проекта.

    Фильтры:
    - brand_id: ID бренда для фильтрации
    - sentiment: Тип тональности (positive, negative, neutral)
    - relevant_only: Только релевантные упоминания
    - exclude_duplicates: Исключить дубликаты
    - hide_read: Скрыть прочитанные упоминания
    - source_type: Тип источника (telegram, rss, web)
    - q: Поиск по заголовку и тексту
    - date_from: Начало временного окна (включительно)
    - date_to: Конец временного окна (включительно)
    - order_by: Сортировка (published_at, relevance_score)
    - sort_order: Направление сортировки (asc, desc)
    """
    if brand_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"message": "Параметр brand_id обязателен"})

    return await service.list_feed(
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


class MentionReadWithDuplicates(MentionRead):
    duplicate_count: int = 0
    similar_count: int = 0
    duplicate_sources: list[DuplicateSource] = []


@project_mentions_router.get("/feed", response_model=list[MentionReadWithDuplicates])
async def list_project_mentions_feed(
    project_id: uuid.UUID,
    brand_id: uuid.UUID,
    sentiment: Sentiment | None = None,
    relevant_only: bool = False,
    hide_read: bool = True,
    source_type: str | None = None,
    q: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    order_by: Literal["published_at", "relevance_score"] = "published_at",
    sort_order: Literal["asc", "desc"] = "desc",
    offset: int = 0,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
):
    """
    Лента упоминаний с дедупликацией.

    Возвращает только оригиналы (is_duplicate=False) + для каждого:
    - duplicate_count: сколько копий найдено
    - similar_count: сколько похожих найдено (дубликаты + соседи по кластеру)
    - duplicate_sources: список источников копий (name, url)
    - hide_read: Скрыть прочитанные упоминания
    - date_from: Начало временного окна (включительно)
    - date_to: Конец временного окна (включительно)
    - sort_order: Направление сортировки (asc, desc)
    """
    repo = MentionRepository(session)
    rows = await repo.list_feed_with_duplicates(
        brand_id,
        sentiment=sentiment,
        relevant_only=relevant_only,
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
    result = []
    for row in rows:
        m = row["mention"]
        item = MentionReadWithDuplicates.model_validate(m)
        item.duplicate_count = row["duplicate_count"]
        item.similar_count = row["similar_count"]
        item.duplicate_sources = [DuplicateSource(name=s["name"], url=s["url"]) for s in row["duplicate_sources"]]
        result.append(item)
    return result
