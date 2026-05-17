from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel


class MentionClusterBase(BaseModel):
    project_id: uuid.UUID
    title: str | None = None
    summary: str | None = None


class MentionClusterCreate(MentionClusterBase):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}


class MentionClusterUpdate(BaseModel):
    title: str | None = None
    summary: str | None = None

    model_config = {"extra": "forbid", "str_strip_whitespace": True}


class MentionClusterRead(MentionClusterBase):
    id: uuid.UUID
    mention_count: int
    first_seen_at: datetime | None
    last_seen_at: datetime | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
