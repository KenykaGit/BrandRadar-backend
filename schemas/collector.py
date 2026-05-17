"""
Схемы для системы коллекторов новостей.
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class NewsItem(BaseModel):
    """
    Унифицированная модель новостной записи.
    Используется для представления статей/постов из разных источников.
    """

    # Уникальный ID записи (из источника)
    id: str
    # Тип источника: "web", "rss", "telegram"
    source: Literal["web", "rss", "telegram"]
    # Заголовок
    title: str
    # Текст / краткое описание
    content: str
    # Ссылка на оригинал
    url: str | None = None
    # Дата публикации
    published_at: datetime | None = None


class CollectorResponse(BaseModel):
    """
    Ответ коллектора с результатами парсинга.
    """

    source: Literal["web", "rss", "telegram"]  # Тип источника
    items: list[NewsItem]  # Список новостей
    error: str | None = None  # Сообщение об ошибке (если возникла проблема)

    @property
    def items_count(self) -> int:
        """Количество элементов в ответе."""
        return len(self.items)


class CollectorLastRunItem(BaseModel):
    """
    Информация о последнем запуске одного коллектора (источника).
    """

    # Идентификатор источника в БД
    source_id: uuid.UUID
    # Читаемое имя источника
    name: str
    # Тип источника: "web", "rss", "telegram"
    source_type: Literal["web", "rss", "telegram"]
    # Флаг активности: False — планировщик полностью игнорирует этот источник
    is_enabled: bool
    # Текущий статус коллектора
    collector_status: Literal["idle", "running", "error", "disabled"]
    # Время последнего успешного сбора данных (None — никогда не запускался)
    last_fetched_at: datetime | None = None
    # Сообщение об ошибке, если последний запуск завершился с ошибкой
    error_message: str | None = None

    model_config = {"from_attributes": True}


class CollectorLastRunResponse(BaseModel):
    """
    Ответ эндпоинта /collector/last-run — список последних времён работы коллекторов.
    """

    collectors: list[CollectorLastRunItem]
    # Общее количество источников
    total: int


class CollectorRunBrandResult(BaseModel):
    """
    Результат запуска пайплайна для одного бренда в рамках ручного запуска коллектора.
    """

    # Идентификатор бренда
    brand_id: uuid.UUID
    # Количество новых упоминаний, сохранённых в БД
    new: int
    # Количество упоминаний, обработанных ML
    ml_processed: int
    # Список ошибок пайплайна (пустой при успехе)
    errors: list[str]


class CollectorRunResponse(BaseModel):
    """
    Ответ эндпоинта POST /collector/run/{source_id} — результат ручного запуска коллектора.

    Сбор данных из источника выполняется однократно, затем полный пайплайн
    (фильтрация, дедупликация, ML, сохранение) запускается для каждого бренда проекта.
    """

    # Идентификатор источника, для которого запускался коллектор
    source_id: uuid.UUID
    # Тип источника
    source_type: Literal["web", "rss", "telegram"]
    # Количество элементов, собранных из источника
    collected: int
    # Результаты пайплайна по каждому бренду проекта
    brands: list[CollectorRunBrandResult]
    # Суммарное количество новых упоминаний по всем брендам
    total_new: int
    # Текст ошибки на этапе сбора данных (None — сбор прошёл успешно)
    error: str | None = None
