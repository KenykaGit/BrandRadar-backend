from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from models.events import EventLevel

_COMPONENT_TO_TYPE: dict[str, str] = {
    "alerting": "alert",
    "ml_pipeline": "ml",
    "api": "settings",
}


class EventKeywordRead(BaseModel):
    """Схема чтения ключевого слова события."""

    id: int
    keyword: str

    model_config = ConfigDict(from_attributes=True)


class EventKeywordAdd(BaseModel):
    """Схема добавления ключевого слова к событию."""

    keyword: str = Field(..., min_length=1, max_length=128)


class EventBase(BaseModel):
    project_id: uuid.UUID | None = None
    level: EventLevel
    component: str = Field(max_length=128)
    message: str
    payload: dict | None = None


class EventCreate(EventBase):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}


class EventRead(EventBase):
    id: int
    created_at: datetime
    updated_at: datetime
    keywords: list[EventKeywordRead] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class EventJournalRead(BaseModel):
    """UI-контракт для страницы журнала аудита."""

    id: int
    time: datetime
    event: str
    type: Literal["alert", "settings", "system", "ml"]
    user: str
    details: str

    model_config = {"from_attributes": True}

    @model_validator(mode="before")
    @classmethod
    def _map_from_event(cls, data: object) -> object:
        if not isinstance(data, dict):
            # SQLAlchemy ORM object — превращаем в dict
            obj = data
            payload: dict = getattr(obj, "payload", None) or {}
            component: str = getattr(obj, "component", "") or ""
            message: str = getattr(obj, "message", "") or ""
            return {
                "id": getattr(obj, "id"),
                "time": getattr(obj, "created_at"),
                "event": message,
                "type": _COMPONENT_TO_TYPE.get(component, "system"),
                "user": payload.get("user", "System"),
                "details": payload.get("details", message),
            }
        # plain dict (напр. из тестов)
        payload = data.get("payload") or {}
        component = data.get("component", "") or ""
        message = data.get("message", "") or ""
        return {
            "id": data.get("id"),
            "time": data.get("created_at"),
            "event": message,
            "type": _COMPONENT_TO_TYPE.get(component, "system"),
            "user": payload.get("user", "System"),
            "details": payload.get("details", message),
        }
