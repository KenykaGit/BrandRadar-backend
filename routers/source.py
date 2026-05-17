import uuid
from typing import Sequence

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from core.dependencies import get_current_user
from models.events import EventLevel
from models.users import User
from schemas import SourceCreate, SourceRead, SourceUpdate
from services import SourceService
from services.event_logger import log_settings_event

# Роутер источников данных
router = APIRouter(prefix="/sources", tags=["Источники данных"])


def get_source_service(
    session: AsyncSession = Depends(db.get_session),
) -> SourceService:
    """Фабрика сервиса источников."""
    return SourceService(session)


@router.get("/{source_id}", response_model=SourceRead)
async def get_source(
    source_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: SourceService = Depends(get_source_service),
):
    """Получить источник по ID."""
    source = await service.get(source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Источник не найден"})
    return source


@router.put("/{source_id}", response_model=SourceRead)
async def update_source(
    source_id: uuid.UUID,
    source_data: SourceUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: SourceService = Depends(get_source_service),
):
    """Обновить источник."""
    source = await service.update(source_id, source_data)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Источник не найден"})

    # Логируем обновление источника — категория Settings
    await log_settings_event(
        session,
        level=EventLevel.INFO,
        message=f"Обновлён источник: {source.name}",
        project_id=source.project_id,
        user=current_user.email,
        details=f"Источник {source_id} обновлён",
        extra={"source_id": str(source_id), "source_type": source.source_type.value},
    )

    return source


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(
    source_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: SourceService = Depends(get_source_service),
):
    """Удалить источник."""
    # Читаем источник заранее — после удаления данные будут недоступны
    source = await service.get(source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Источник не найден"})

    result = await service.delete(source_id)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Источник не найден"})

    # Логируем удаление источника — категория Settings
    await log_settings_event(
        session,
        level=EventLevel.INFO,
        message=f"Удалён источник: {source.name}",
        project_id=source.project_id,
        user=current_user.email,
        details=f"Источник {source_id} удалён",
        extra={"source_id": str(source_id), "source_type": source.source_type.value},
    )


# Вложенные роутеры для источников в рамках проекта
project_sources_router = APIRouter(prefix="/projects/{project_id}/sources", tags=["Источники данных"])


@project_sources_router.get("/", response_model=Sequence[SourceRead])
async def list_project_sources(
    project_id: uuid.UUID,
    enabled_only: bool = False,
    offset: int = 0,
    limit: int = 100,
    current_user: User = Depends(get_current_user),
    service: SourceService = Depends(get_source_service),
):
    """Получить список источников проекта."""
    return await service.list_by_project(project_id, enabled_only=enabled_only, offset=offset, limit=limit)


@project_sources_router.post("/", response_model=SourceRead, status_code=status.HTTP_201_CREATED)
async def create_project_source(
    project_id: uuid.UUID,
    source_data: SourceCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: SourceService = Depends(get_source_service),
):
    """Создать новый источник для проекта."""
    source = await service.create(source_data, project_id)

    # Логируем создание источника — категория Settings
    await log_settings_event(
        session,
        level=EventLevel.INFO,
        message=f"Создан источник: {source.name}",
        project_id=project_id,
        user=current_user.email,
        details=f"Источник типа {source.source_type.value} добавлен в проект",
        extra={"source_id": str(source.id), "source_type": source.source_type.value},
    )

    return source
