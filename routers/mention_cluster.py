import uuid
from typing import Sequence

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from core.dependencies import get_current_user
from models.users import User
from schemas import MentionClusterRead, MentionClusterUpdate
from services import MentionClusterService

# Роутер кластеров упоминаний
router = APIRouter(prefix="/clusters", tags=["Кластеры упоминаний"])


def get_mention_cluster_service(
    session: AsyncSession = Depends(db.get_session),
) -> MentionClusterService:
    """Фабрика сервиса кластеров упоминаний."""
    return MentionClusterService(session)


@router.get("/{cluster_id}", response_model=MentionClusterRead)
async def get_mention_cluster(
    cluster_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: MentionClusterService = Depends(get_mention_cluster_service),
):
    """Получить кластер упоминаний по ID."""
    cluster = await service.get(cluster_id)
    if cluster is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Кластер не найден"})
    return cluster


@router.put("/{cluster_id}", response_model=MentionClusterRead)
async def update_mention_cluster(
    cluster_id: uuid.UUID,
    cluster_data: MentionClusterUpdate,
    current_user: User = Depends(get_current_user),
    service: MentionClusterService = Depends(get_mention_cluster_service),
):
    """Обновить кластер упоминаний (название, краткое описание)."""
    cluster = await service.update(cluster_id, cluster_data)
    if cluster is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Кластер не найден"})
    return cluster


@router.delete("/{cluster_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mention_cluster(
    cluster_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    service: MentionClusterService = Depends(get_mention_cluster_service),
):
    """Удалить кластер упоминаний."""
    result = await service.delete(cluster_id)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "Кластер не найден"})


# Вложенный роутер для кластеров проекта
project_clusters_router = APIRouter(prefix="/projects/{project_id}/clusters", tags=["Кластеры упоминаний"])


@project_clusters_router.get("/", response_model=Sequence[MentionClusterRead])
async def list_project_mention_clusters(
    project_id: uuid.UUID,
    offset: int = 0,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    service: MentionClusterService = Depends(get_mention_cluster_service),
):
    """
    Получить список кластеров упоминаний проекта.

    Параметры:
    - offset: Начальная позиция для пагинации
    - limit: Максимальное количество результатов
    """
    return await service.list_by_project(project_id, offset=offset, limit=limit)
