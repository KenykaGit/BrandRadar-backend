import uuid
from typing import Sequence

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from core.dependencies import get_current_user
from models.events import EventLevel
from models.users import User
from schemas import ProjectCreate, ProjectRead, ProjectUpdate
from services import ProjectService
from services.event_logger import log_settings_event

# Роутер проектов
router = APIRouter(prefix="/projects", tags=["Проекты"])


def get_project_service(
    session: AsyncSession = Depends(db.get_session),
) -> ProjectService:
    """Фабрика сервиса проектов."""
    return ProjectService(session)


@router.get("/", response_model=Sequence[ProjectRead])
async def list_projects(
    offset: int = 0,
    limit: int = 100,
    current_user: User = Depends(get_current_user),
    service: ProjectService = Depends(get_project_service),
):
    """Получить список активных проектов пользователя."""
    return await service.list_active(offset=offset, limit=limit)


@router.post("/", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
async def create_project(
    project_data: ProjectCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: ProjectService = Depends(get_project_service),
):
    """Создать новый проект."""
    project = await service.create(project_data)

    # Логируем создание проекта — категория Settings
    await log_settings_event(
        session,
        level=EventLevel.INFO,
        message=f"Создан проект: {project.name}",
        project_id=project.id,
        user=current_user.email,
        details=f"Проект «{project.name}» создан",
        extra={"project_id": str(project.id)},
    )

    return project


@router.get("/{project_id}", response_model=ProjectRead)
async def get_project(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: ProjectService = Depends(get_project_service),
):
    """Получить проект по ID."""
    project = await service.get(project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Проект не найден"})
    return project


@router.put("/{project_id}", response_model=ProjectRead)
async def update_project(
    project_id: uuid.UUID,
    project_data: ProjectUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: ProjectService = Depends(get_project_service),
):
    """Обновить проект."""
    project = await service.update(project_id, project_data)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Проект не найден"})

    # Логируем обновление проекта — категория Settings
    await log_settings_event(
        session,
        level=EventLevel.INFO,
        message=f"Обновлён проект: {project.name}",
        project_id=project_id,
        user=current_user.email,
        details=f"Проект «{project.name}» обновлён",
        extra={"project_id": str(project_id)},
    )

    return project


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: ProjectService = Depends(get_project_service),
):
    """Удалить проект."""
    # Получаем проект заранее — после удаления данные недоступны
    project = await service.get(project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Проект не найден"})

    result = await service.delete(project_id)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Проект не найден"})

    # Логируем удаление проекта — категория Settings
    await log_settings_event(
        session,
        level=EventLevel.INFO,
        message=f"Удалён проект: {project.name}",
        user=current_user.email,
        details=f"Проект «{project.name}» удалён",
        extra={"project_id": str(project_id)},
    )
