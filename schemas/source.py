"""
Схемы для источников данных (Source).

Поле config хранит специфичные для типа источника параметры:
  - TELEGRAM: {"channel": "username_или_id"}
  - RSS:       {"url": "https://example.com/rss.xml"}
  - WEB:       {}

Примеры:
    {"channel": "brand_radar_case"}          # Telegram
    {"url": "https://example.com/rss.xml"}   # RSS
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from models.sources import CollectorStatus, SourceType


class SourceBase(BaseModel):
    source_type: SourceType
    name: str = Field(max_length=256)
    config: dict = Field(default_factory=dict)
    is_enabled: bool = True


class SourceCreate(SourceBase):
    """
    Схема создания источника с валидацией конфигурации.

    Для TELEGRAM: config["channel"] обязателен и не должен быть пустым.
    Для RSS:      config["url"] обязателен и не должен быть пустым.
    """

    model_config = {"extra": "forbid", "str_strip_whitespace": True}

    @model_validator(mode="after")
    def validate_config(self) -> "SourceCreate":
        """Проверяет корректность config в зависимости от типа источника."""
        if self.source_type == SourceType.TELEGRAM:
            channel = self.config.get("channel")
            if not channel or not str(channel).strip():
                raise ValueError(
                    "Для источника типа TELEGRAM поле config.channel обязательно. "
                    "Укажите username канала (например: 'my_channel') "
                    "или числовой ID (например: '-1001234567890')."
                )
            self.config["channel"] = str(channel).strip()

        elif self.source_type == SourceType.RSS:
            url = self.config.get("url")
            if not url or not str(url).strip():
                raise ValueError(
                    "Для источника типа RSS поле config.url обязательно. "
                    "Укажите URL RSS-ленты (например: 'https://example.com/rss.xml')."
                )
            self.config["url"] = str(url).strip()

        return self


class SourceUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=256)
    config: dict | None = None
    is_enabled: bool | None = None

    model_config = {"extra": "forbid", "str_strip_whitespace": True}


class SourceRead(SourceBase):
    id: uuid.UUID
    project_id: uuid.UUID
    collector_status: CollectorStatus
    last_fetched_at: datetime | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
