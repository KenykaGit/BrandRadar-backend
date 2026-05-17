import uuid
from typing import Sequence

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import db
from core.dependencies import get_current_user
from models.events import EventLevel
from models.users import User
from schemas.brand import BrandCreate, BrandRead, BrandUpdate
from services import BrandService
from services.event_logger import log_settings_event

router = APIRouter(
    prefix="/projects/{project_id}/brands",
    tags=["Бренды"],
)


def get_brand_service(
    session: AsyncSession = Depends(db.get_session),
) -> BrandService:
    return BrandService(session)


@router.get("/", response_model=Sequence[BrandRead])
async def list_brands(
    project_id: uuid.UUID,
    offset: int = 0,
    limit: int = 100,
    _: User = Depends(get_current_user),
    service: BrandService = Depends(get_brand_service),
):
    """Получить список брендов проекта."""
    return await service.list_by_project(project_id, offset=offset, limit=limit)


@router.post("/", response_model=BrandRead, status_code=status.HTTP_201_CREATED)
async def create_brand(
    project_id: uuid.UUID,
    brand_data: BrandCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: BrandService = Depends(get_brand_service),
):
    """Создать новый бренд в проекте."""
    # service.create() возвращает бренд с eager-loaded коллекциями ключевых слов —
    # дополнительный get_with_keywords() не нужен (N+1 устранён).
    brand = await service.create(project_id, brand_data)

    # Логируем создание бренда — категория Settings
    await log_settings_event(
        session,
        level=EventLevel.INFO,
        message=f"Создан бренд: {brand.name}",
        project_id=project_id,
        user=current_user.email,
        details=f"Бренд «{brand.name}» добавлен в проект",
        extra={"brand_id": str(brand.id)},
    )

    return brand


@router.get("/{brand_id}", response_model=BrandRead)
async def get_brand(
    project_id: uuid.UUID,
    brand_id: uuid.UUID,
    _: User = Depends(get_current_user),
    service: BrandService = Depends(get_brand_service),
):
    """Получить бренд по ID с ключевыми словами."""
    brand = await service.get_with_keywords(brand_id)
    if brand is None or brand.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"message": "Бренд не найден"},
        )
    return brand


@router.put("/{brand_id}", response_model=BrandRead)
async def update_brand(
    project_id: uuid.UUID,
    brand_id: uuid.UUID,
    brand_data: BrandUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: BrandService = Depends(get_brand_service),
):
    """Обновить бренд (название и/или ключевые слова)."""
    existing = await service.get(brand_id)
    if existing is None or existing.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"message": "Бренд не найден"},
        )
    # service.update() → repo.replace_keywords() уже возвращает eager-loaded бренд;
    # дополнительный get_with_keywords() убран (N+1 устранён).
    updated_brand = await service.update(brand_id, brand_data)

    # Логируем обновление бренда — категория Settings
    await log_settings_event(
        session,
        level=EventLevel.INFO,
        message=f"Обновлён бренд: {existing.name}",
        project_id=project_id,
        user=current_user.email,
        details=f"Бренд «{existing.name}» обновлён",
        extra={"brand_id": str(brand_id)},
    )

    return updated_brand or existing


@router.delete("/{brand_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_brand(
    project_id: uuid.UUID,
    brand_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(db.get_session),
    service: BrandService = Depends(get_brand_service),
):
    """Удалить бренд."""
    existing = await service.get(brand_id)
    if existing is None or existing.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"message": "Бренд не найден"},
        )
    await service.delete(brand_id)

    # Логируем удаление бренда — категория Settings
    await log_settings_event(
        session,
        level=EventLevel.INFO,
        message=f"Удалён бренд: {existing.name}",
        project_id=project_id,
        user=current_user.email,
        details=f"Бренд «{existing.name}» удалён из проекта",
        extra={"brand_id": str(brand_id)},
    )
