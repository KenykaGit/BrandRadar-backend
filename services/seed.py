"""
Инициализация системных данных при первом запуске:
- Системный проект с фиксированным id=0 (UUID nil)
- 3 источника: Web, RSS, Telegram
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.projects import Project
from models.sources import Source, SourceType

logger = logging.getLogger(__name__)

SYSTEM_PROJECT_NAME = "__system__"

# Фиксированный "нулевой" UUID для системного проекта.
# Использование nil UUID (все нули) гарантирует предсказуемый id=0
# и упрощает ссылки на системный проект из других сервисов.
SYSTEM_PROJECT_ID = uuid.UUID(int=0)

SEED_SOURCES = [
    {"name": "Web", "source_type": SourceType.WEB, "config": {}},
    {"name": "RSS", "source_type": SourceType.RSS, "config": {"url": "http://rss-brandradar.ingress.prodcontest.com/rss.xml"}},
    {"name": "Telegram", "source_type": SourceType.TELEGRAM, "config": {"channel": "brand_radar_case"}},
]


async def run_seed(session: AsyncSession) -> None:
    # --- Системный проект ---
    result = await session.execute(select(Project).where(Project.id == SYSTEM_PROJECT_ID))
    project = result.scalar_one_or_none()

    if project is None:
        project = Project(id=SYSTEM_PROJECT_ID, name=SYSTEM_PROJECT_NAME)
        session.add(project)
        await session.flush()
        logger.info("Seed: создан системный проект с id=%s", SYSTEM_PROJECT_ID)

    # --- Источники ---
    for src_data in SEED_SOURCES:
        result = await session.execute(
            select(Source).filter(
                Source.project_id == project.id,
                Source.source_type == src_data["source_type"],
                Source.name == src_data["name"],
            )
        )
        source = result.scalar_one_or_none()

        if not source:
            source = Source(
                project_id=project.id,
                source_type=src_data["source_type"],
                name=src_data["name"],
                config=src_data["config"],
            )
            session.add(source)
            logger.info("Seed: создан источник '%s'", src_data["name"])

    await session.commit()
    logger.info("Seed: завершён успешно")


async def get_system_project_id(session: AsyncSession) -> uuid.UUID | None:
    """Возвращает project_id системного проекта.

    Поиск ведётся по фиксированному id, а не по имени,
    чтобы исключить зависимость от строкового значения SYSTEM_PROJECT_NAME.
    """
    result = await session.execute(select(Project).where(Project.id == SYSTEM_PROJECT_ID))
    project = result.scalar_one_or_none()
    return project.id if project else None
