from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class ProjectBase(BaseModel):
    name: str = Field(max_length=256)
    description: str | None = None


class ProjectCreate(ProjectBase):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=256)
    description: str | None = None
    is_active: bool | None = None

    model_config = {"extra": "forbid", "str_strip_whitespace": True}


class ProjectRead(ProjectBase):
    id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
