from datetime import datetime
from typing import AsyncGenerator

from decouple import config
from sqlalchemy import DateTime, func
from sqlalchemy.engine.url import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    """created_at / updated_at, проставляются автоматически."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class Database:
    def __init__(self, statement_cache_size: int | None = None):
        # Значения по умолчанию безопасны и не содержат реальных учётных данных
        DB_USER = config("DB_USER", default="postgres")
        DB_PASSWORD = config("DB_PASSWORD", default="")
        DB_HOST = config("DB_HOST", default="localhost")
        DB_PORT = config("DB_PORT", default="5432", cast=int)
        DB_NAME = config("DB_NAME", default="proddb")

        self.db_url = URL.create(
            drivername="postgresql+asyncpg",
            username=DB_USER,
            password=DB_PASSWORD,
            host=DB_HOST,
            port=DB_PORT,
            database=DB_NAME,
        )

        connect_args = {}
        if statement_cache_size is not None:
            connect_args["statement_cache_size"] = statement_cache_size

        # Размер пула соединений вынесен в env-переменные для масштабирования.
        # При нескольких Gunicorn-воркерах формула: pool_size * workers <= postgres max_connections.
        # По умолчанию: pool_size=5, max_overflow=10 → 15 соединений на воркер.
        # При 4 воркерах: 4 * 15 = 60 соединений — в пределах postgres default max_connections=100.
        # Увеличивать pool_size имеет смысл только при конкретно измеренных pool timeouts.
        db_pool_size = config("DB_POOL_SIZE", default=5, cast=int)
        db_max_overflow = config("DB_MAX_OVERFLOW", default=10, cast=int)
        # pool_timeout: время ожидания свободного соединения из пула (сек).
        db_pool_timeout = config("DB_POOL_TIMEOUT", default=30, cast=int)

        self.engine = create_async_engine(
            self.db_url,
            connect_args=connect_args,
            pool_pre_ping=True,
            pool_size=db_pool_size,
            max_overflow=db_max_overflow,
            pool_recycle=1800,
            pool_timeout=db_pool_timeout,
        )

        self.async_session_maker = async_sessionmaker(
            self.engine,
            expire_on_commit=False,
            autocommit=False,
            autoflush=False,
        )

    async def get_session(self) -> AsyncGenerator[AsyncSession, None]:
        async with self.async_session_maker() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()

    async def create_all(self):
        async with self.engine.begin() as conn:
            await conn.execute(__import__("sqlalchemy").text("CREATE EXTENSION IF NOT EXISTS vector"))
            await conn.run_sync(Base.metadata.create_all)

    async def drop_all(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)


db = Database()
