"""Эндпоинты для запуска пайплайна сбора и ML-обработки упоминаний."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from core.dependencies import get_current_user, get_db_session
from services.ml_client import MLClient
from services.pipeline import PipelineResult, run_pipeline

router = APIRouter(
    prefix="/pipeline",
    tags=["pipeline"],
    dependencies=[Depends(get_current_user)],
)


class RunPipelineRequest(BaseModel):
    source_id: uuid.UUID
    brand_id: uuid.UUID


class RunPipelineResponse(BaseModel):
    source_id: uuid.UUID
    collected: int
    new: int
    ml_processed: int
    errors: list[str]


@router.post("/run", response_model=RunPipelineResponse)
async def run(
    req: RunPipelineRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> RunPipelineResponse:
    """Запускает полный цикл для источника: сбор новостей → сохранение → ML."""
    # Получаем долгоживущий ML-клиент из состояния приложения
    ml_client: MLClient | None = getattr(request.app.state, "ml_client", None)
    result: PipelineResult = await run_pipeline(req.source_id, req.brand_id, session, ml_client=ml_client)
    return RunPipelineResponse(
        source_id=result.source_id,
        collected=result.collected,
        new=result.new,
        ml_processed=result.ml_processed,
        errors=result.errors,
    )
