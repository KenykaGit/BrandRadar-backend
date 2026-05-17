import logging
from contextlib import asynccontextmanager
from os import getenv

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError
from sqlalchemy import text
from starlette.middleware.gzip import GZipMiddleware

from core.database import db
from core.exceptions import base_exception_handler, internal_error_handler, validation_error_handler
from infrastructure.cache import cache
from models.events import EventLevel
from models.health_checks import HealthStatus

# Импорт роутеров
from routers import (
    alert,
    alert_rule,
    analytics,
    auth,
    brand,
    collector,
    event,
    health_check,
    mention,
    mention_cluster,
    pipeline,
    project,
    source,
    users,
)
from repositories.health_check import HealthCheckRepository
from services.collector.base import reset_http_client, set_http_client
from services.event_logger import log_ml_event, log_system_event
from services.ml_client import MLClient
from services.seed import run_seed

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Инициализация Redis-кэша для аналитических эндпоинтов.
    # При отсутствии REDIS_URL работает как no-op — API не падает без Redis.
    await cache.connect()

    # Инициализация глобального HTTP-клиента для коллекторов новостей.
    # HTTP-клиент нужен API для ручных эндпоинтов /collector/* (не для планировщика —
    # он перенесён в отдельный collector_worker контейнер).
    async with httpx.AsyncClient() as http_client:
        set_http_client(http_client)

        # Инициализация долгоживущего ML-клиента — переиспользует соединение.
        # ML-клиент нужен API для эндпоинтов, требующих ML (pipeline/run).
        ml_client = MLClient()
        app.state.ml_client = ml_client

        # Инициализация данных по умолчанию
        async with db.async_session_maker() as session:
            await run_seed(session)

        # Обновление статуса здоровья компонентов после старта
        try:
            async with db.async_session_maker() as health_session:
                health_repo = HealthCheckRepository(health_session)

                # Проверка доступности БД — простой SELECT без бизнес-логики
                try:
                    await health_session.execute(text("SELECT 1"))
                    db_status = "healthy"
                except Exception:
                    logger.exception("БД недоступна при старте приложения")
                    db_status = "unhealthy"

                # Проверка доступности ML — лёгкий GET /health без инференса
                try:
                    ml_ok = await ml_client.health()
                    ml_status = "healthy" if ml_ok else "unhealthy"
                except Exception:
                    logger.exception("ML-сервис недоступен при старте приложения")
                    ml_status = "unhealthy"

                await health_repo.upsert("database", HealthStatus(db_status))
                await health_repo.upsert("ml_service", HealthStatus(ml_status))
                # Фиксируем изменения — async_session_maker не коммитит автоматически
                await health_session.commit()
                logger.info(
                    "Health-check при старте: database=%s, ml_service=%s",
                    db_status,
                    ml_status,
                )

                # Логируем системное событие — запуск приложения (категория System)
                await log_system_event(
                    health_session,
                    level=EventLevel.INFO,
                    message="Система запущена",
                    details=f"database={db_status}, ml_service={ml_status}",
                    extra={"db_status": db_status, "ml_status": ml_status},
                )

                # Логируем ML-событие при старте — только если сервис недоступен (категория ML)
                if ml_status == "unhealthy":
                    await log_ml_event(
                        health_session,
                        level=EventLevel.WARNING,
                        message="ML-сервис недоступен при старте системы",
                        details="ML-сервис не ответил на GET /health при инициализации приложения",
                    )

                await health_session.commit()

        except Exception:
            # Ошибка health-check не должна прерывать запуск приложения
            logger.exception("Не удалось выполнить health-check при старте приложения")

        # Планировщик сбора данных перенесён в отдельный collector_worker контейнер.
        # API-сервер не запускает фоновые задачи сбора — только HTTP.

        yield

        print("Until next time! Bye!")
        # Закрыть ML-клиент перед завершением
        await ml_client.close()
        # Явно обнулить HTTP-клиент после завершения lifespan
        reset_http_client()

    # Закрываем Redis после завершения HTTP-клиента
    await cache.close()


app = FastAPI(lifespan=lifespan)


@app.get("/")
def read_root():
    return {"Hello": "World"}


@app.get("/ping", include_in_schema=False)
def ping():
    """
    Лёгкий эндпоинт для Docker/Kubernetes health check.
    Не обращается к БД — только подтверждает, что процесс жив.
    """
    return {"status": "ok"}


# CORS конфигурация: читается из переменной окружения ALLOWED_ORIGINS,
# или используется значение по умолчанию для локальной разработки
_default_origins = [
    "https://localhost",
    "http://localhost",
    "https://localhost:80",
    "http://localhost:80",
    "https://team-54-backend-98b811.pages.prodcontest.ru",
]
origins = getenv("ALLOWED_ORIGINS", ",".join(_default_origins)).split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    # Ограниченный список методов и заголовков вместо wildcard "*".
    # HEAD включён для совместимости с клиентами мониторинга и кеширующими прокси.
    allow_methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
)

# GZip сжатие ответов — сокращает трафик для JSON-лент и аналитики в 3-5 раз.
# minimum_size=1000: файлы меньше 1KB не сжимаются (CPU overhead не оправдан).
# Middleware применяется ко всем Content-Type, включая application/json.
app.add_middleware(GZipMiddleware, minimum_size=1000)


app.add_exception_handler(HTTPException, base_exception_handler)
app.add_exception_handler(Exception, internal_error_handler)
app.add_exception_handler(RequestValidationError, validation_error_handler)
app.add_exception_handler(ValidationError, validation_error_handler)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(brand.router)
app.include_router(project.router)
app.include_router(source.router)
app.include_router(source.project_sources_router)
app.include_router(mention.router)
app.include_router(mention.project_mentions_router)
app.include_router(alert.router)
app.include_router(alert.project_alerts_router)
app.include_router(alert_rule.router)
app.include_router(alert_rule.project_alert_rules_router)
app.include_router(event.router)
app.include_router(event.project_events_router)
app.include_router(event.system_events_router)
app.include_router(health_check.health_router)
app.include_router(health_check.project_health_router)
app.include_router(mention_cluster.router)
app.include_router(mention_cluster.project_clusters_router)
app.include_router(collector.router)
app.include_router(pipeline.router)
app.include_router(analytics.router)
