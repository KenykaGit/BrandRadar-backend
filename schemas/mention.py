from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from models.mentions import Sentiment


class SimilarMention(BaseModel):
    """Элемент ответа эндпоинта /{mention_id}/similar.

    Представляет одно похожее упоминание с типом связи:
      - relation='duplicate': одинаковый fingerprint (дедупликация);
      - relation='cluster': сосед по семантическому кластеру.
    """

    id: uuid.UUID
    title: str | None
    text: str
    url: str | None
    published_at: datetime
    source_name: str
    sentiment_label: str | None
    relevance_score: float | None
    relation: str  # "duplicate" | "cluster"

    model_config = {"from_attributes": True}


class MentionBase(BaseModel):
    brand_id: uuid.UUID
    source_id: uuid.UUID
    external_id: str = Field(max_length=512)
    url: str | None = None
    title: str | None = None
    text: str
    author: str | None = Field(default=None, max_length=512)
    published_at: datetime


class MentionCreate(MentionBase):
    fingerprint: str | None = Field(default=None, max_length=128)

    model_config = {"extra": "forbid", "str_strip_whitespace": True}


class MentionUpdate(BaseModel):
    relevance_label: str | None = Field(default=None, max_length=64)
    relevance_score: float | None = Field(default=None, ge=0, le=1)
    sentiment_label: Sentiment | None = None
    sentiment_score: float | None = Field(default=None, ge=0, le=1)
    cluster_id: uuid.UUID | None = None
    ml_metadata: dict | None = None
    is_duplicate: bool | None = None

    model_config = {"extra": "forbid", "str_strip_whitespace": True}


class MentionRead(MentionBase):
    id: uuid.UUID
    relevance_label: str | None
    relevance_score: float | None
    sentiment_label: Sentiment | None
    sentiment_score: float | None
    cluster_id: uuid.UUID | None
    ml_metadata: dict | None
    is_duplicate: bool
    is_read: bool
    fingerprint: str | None
    created_at: datetime
    updated_at: datetime
    duplicate_count: int = 0
    similar_count: int = 0
    duplicate_sources: list["DuplicateSource"] = []

    # Позволяет создавать схему из ORM-объектов SQLAlchemy через model_validate()
    model_config = {"from_attributes": True}


class DuplicateSource(BaseModel):
    name: str  # название источника
    url: str | None  # ссылка на дубликат

    model_config = {"from_attributes": True}
