from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# Brand
# ---------------------------------------------------------------------------


class BrandBase(BaseModel):
    project_id: uuid.UUID
    name: str = Field(max_length=256)


Keyword = Annotated[str, Field(min_length=1, max_length=100)]


def _check_no_duplicates(values: list[str], field_label: str) -> list[str]:
    """Проверяет отсутствие дублирующихся строк в списке — O(n).

    Собирает все дубликаты для вывода в одном сообщении ошибки.
    Возвращает исходный список при отсутствии дубликатов.
    """
    seen: set[str] = set()
    dups: set[str] = set()
    for value in values:
        if value in seen:
            dups.add(value)
        seen.add(value)
    if dups:
        raise ValueError(f"Список {field_label} содержит дубликаты: {sorted(dups)}")
    return values


class BrandCreate(BaseModel):
    name: str = Field(max_length=256)
    keywords: list[Keyword] = Field(default_factory=list)
    exclusions: list[Keyword] = Field(default_factory=list)
    risk_keywords: list[Keyword] = Field(default_factory=list)
    positive_keywords: list[Keyword] = Field(default_factory=list)

    model_config = {"extra": "forbid", "str_strip_whitespace": True}

    @field_validator("keywords", mode="after")
    @classmethod
    def check_keyword_duplicates(cls, v: list[str]) -> list[str]:
        return _check_no_duplicates(v, "ключевых слов")

    @field_validator("exclusions", mode="after")
    @classmethod
    def check_exclusive_duplicates(cls, v: list[str]) -> list[str]:
        return _check_no_duplicates(v, "исключенных слов")

    @field_validator("risk_keywords", mode="after")
    @classmethod
    def check_risk_keyword_duplicates(cls, v: list[str]) -> list[str]:
        return _check_no_duplicates(v, "риск-слов")

    @field_validator("positive_keywords", mode="after")
    @classmethod
    def check_positive_keyword_duplicates(cls, v: list[str]) -> list[str]:
        return _check_no_duplicates(v, "позитив-слов")


class BrandUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=256)
    keywords: list[Keyword] | None = None
    exclusions: list[Keyword] | None = None
    risk_keywords: list[Keyword] | None = None
    positive_keywords: list[Keyword] | None = None

    model_config = {"extra": "forbid", "str_strip_whitespace": True}


class BrandRead(BrandBase):
    id: uuid.UUID
    keywords: list[Keyword]
    exclusions: list[Keyword]
    risk_keywords: list[Keyword]
    positive_keywords: list[Keyword]
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("keywords", "exclusions", "risk_keywords", "positive_keywords", mode="before")
    @classmethod
    def extract_values(cls, v):
        if v and hasattr(v[0], "value"):
            return [item.value for item in v]
        return v
