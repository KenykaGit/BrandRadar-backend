from __future__ import annotations

import uuid
from typing import Any, Sequence

from sqlalchemy import inspect, select
from sqlalchemy.ext.asyncio import AsyncSession

# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------


class BaseRepository[T]:
    """
    Обобщённый репозиторий с типовыми CRUD-операциями.
    Конкретные репозитории наследуются и добавляют доменную логику.
    """

    model: type[T]

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, entity_id: uuid.UUID | int) -> T | None:
        return await self.session.get(self.model, entity_id)

    async def list_all(
        self,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[T]:
        stmt = select(self.model).offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def create(self, **kwargs: Any) -> T:
        instance = self.model(**kwargs)
        self.session.add(instance)
        await self.session.flush()
        # Перечитываем серверные поля (created_at, updated_at и другие onupdate/default)
        # чтобы FastAPI не получил MissingGreenlet при сериализации lazy-атрибутов
        await self.session.refresh(instance)
        return instance

    async def update_by_id(
        self,
        entity_id: uuid.UUID | int,
        **kwargs: Any,
    ) -> T | None:
        """
        Обновляет поля сущности по идентификатору.

        Перед применением setattr проверяет, что каждый переданный ключ
        является реальной колонкой модели — защита от случайной перезаписи
        атрибутов ORM или внедрения произвольных имён.

        После flush выполняется refresh, чтобы ORM-экземпляр содержал
        актуальные серверные значения (updated_at и другие onupdate-поля),
        вычисляемые на стороне БД — без этого FastAPI падает с MissingGreenlet
        при попытке сериализовать lazy-атрибут вне async-контекста.
        """
        instance = await self.get_by_id(entity_id)
        if instance is None:
            return None
        # Допустимые ключи — только колонки таблицы модели
        allowed = {col.key for col in inspect(self.model).mapper.column_attrs}
        for key, value in kwargs.items():
            if key not in allowed:
                raise ValueError(f"Поле '{key}' не является допустимой колонкой модели {self.model.__name__}")
            setattr(instance, key, value)
        await self.session.flush()
        # Перечитываем серверные поля (updated_at, onupdate-триггеры)
        await self.session.refresh(instance)
        return instance

    async def delete_by_id(self, entity_id: uuid.UUID | int) -> bool:
        instance = await self.get_by_id(entity_id)
        if instance is None:
            return False
        await self.session.delete(instance)
        await self.session.flush()
        return True
