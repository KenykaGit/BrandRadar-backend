import asyncio
import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

# Добавляем корень проекта в sys.path, чтобы импортировать модели из backend/
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.database import Base  # noqa: E402

# Импортируем все модели, чтобы их метаданные попали в Base.metadata
import models  # noqa: E402, F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_url() -> str:
    """Формирует DATABASE_URL из переменных окружения (те же что в core/database.py)."""
    from decouple import config as env

    user = env("DB_USER", default="postgres")
    password = env("DB_PASSWORD", default="")
    host = env("DB_HOST", default="localhost")
    port = env("DB_PORT", default="5432")
    name = env("DB_NAME", default="proddb")
    return f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{name}"


def run_migrations_offline() -> None:
    """Offline-режим: генерирует SQL без подключения к БД (например, для ревью)."""
    context.configure(
        url=get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    # transaction_per_migration=True: каждая ревизия выполняется в своей транзакции.
    # Это необходимо для поддержки CREATE INDEX CONCURRENTLY в миграции 0003 —
    # CONCURRENTLY не допускается внутри транзакционного блока, поэтому Alembic
    # должен фиксировать/откатывать каждую ревизию отдельно.
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Online-режим: применяет миграции через async-соединение."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_url()

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        # pgvector extension создаётся внутри самой миграции 0001 через
        # op.execute("CREATE EXTENSION IF NOT EXISTS vector") —
        # не дублируем здесь, чтобы не выполнять DDL вне транзакционного контекста
        # alembic (context.begin_transaction).
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
