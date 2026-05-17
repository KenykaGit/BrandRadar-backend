"""
Тесты API-контрактов через FastAPI TestClient.

Стратегия:
- Используем httpx.AsyncClient + ASGITransport (рекомендованный способ для FastAPI).
- Мокируем get_current_user для обхода JWT-аутентификации.
- Мокируем зависимости сервисов через app.dependency_overrides.
- Проверяем статус-коды, формат ответов и консистентность контрактов.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from core.dependencies import get_current_user
from models.alerts import AlertStatus
from models.users import User
from routers.health_check import get_health_check_service


# ---------------------------------------------------------------------------
# Фикстуры
# ---------------------------------------------------------------------------

def _make_mock_user() -> User:
    """Создаёт мок пользователя для обхода аутентификации."""
    user = MagicMock(spec=User)
    user.id = uuid.uuid4()
    user.email = "test@example.com"
    user.is_active = True
    return user


def _make_mock_alert(project_id: uuid.UUID | None = None, status: AlertStatus = AlertStatus.FIRED) -> MagicMock:
    """Создаёт мок объекта Alert для тестов."""
    alert = MagicMock()
    alert.id = uuid.uuid4()
    alert.project_id = project_id or uuid.uuid4()
    alert.brand_id = uuid.uuid4()
    alert.cluster_id = None
    alert.status = status
    alert.title = "Тестовый алерт"
    alert.message = "Тестовое сообщение"
    alert.threshold = 10
    alert.window_seconds = 3600
    alert.cooldown_seconds = 3600
    alert.actual_count = 15
    alert.fired_at = datetime.now(timezone.utc)
    alert.acknowledged_at = None
    alert.resolved_at = None
    alert.created_at = datetime.now(timezone.utc)
    alert.updated_at = datetime.now(timezone.utc)
    return alert


@pytest.fixture
def mock_user():
    """Фикстура: мок аутентифицированного пользователя."""
    return _make_mock_user()


@pytest.fixture
def override_auth(mock_user):
    """
    Переопределяет зависимость get_current_user в приложении.
    После теста восстанавливает оригинальные зависимости.
    """
    app.dependency_overrides[get_current_user] = lambda: mock_user
    yield mock_user
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Тест 1: GET /alerts/{id} — 404 при несуществующем алерте
# ---------------------------------------------------------------------------

async def test_get_alert_not_found(override_auth):
    """GET /alerts/{id} при несуществующем ID должен возвращать 404."""
    alert_id = uuid.uuid4()

    with patch("routers.alert.AlertService") as mock_svc_cls:
        mock_svc = AsyncMock()
        mock_svc.get.return_value = None
        mock_svc_cls.return_value = mock_svc

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(f"/alerts/{alert_id}")

    assert response.status_code == 404
    body = response.json()
    # Проверяем консистентный формат ошибок: {code, message, path}
    assert "code" in body
    assert "message" in body
    assert "path" in body


# ---------------------------------------------------------------------------
# Тест 2: POST /alerts/{id}/acknowledge — успешное подтверждение
# ---------------------------------------------------------------------------

async def test_acknowledge_alert_success(override_auth):
    """POST /alerts/{id}/acknowledge при валидном алерте должен возвращать 200."""
    mock_alert = _make_mock_alert()
    alert_id = mock_alert.id

    with (
        patch("routers.alert.AlertService") as mock_svc_cls,
        patch("services.event_logger._write", new_callable=AsyncMock),
    ):
        mock_svc = AsyncMock()
        mock_svc.acknowledge.return_value = mock_alert
        mock_svc_cls.return_value = mock_svc

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(f"/alerts/{alert_id}/acknowledge")

    assert response.status_code == 200
    body = response.json()
    assert "id" in body
    assert "status" in body


# ---------------------------------------------------------------------------
# Тест 3: POST /alerts/{id}/acknowledge — 404 при несуществующем алерте
# ---------------------------------------------------------------------------

async def test_acknowledge_alert_not_found(override_auth):
    """POST /alerts/{id}/acknowledge при несуществующем алерте должен вернуть 404."""
    alert_id = uuid.uuid4()

    with patch("routers.alert.AlertService") as mock_svc_cls:
        mock_svc = AsyncMock()
        mock_svc.acknowledge.return_value = None
        mock_svc_cls.return_value = mock_svc

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(f"/alerts/{alert_id}/acknowledge")

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Тест 4: DELETE /alerts/{id} — должен возвращать 501 (not implemented)
# ---------------------------------------------------------------------------

async def test_delete_alert_not_implemented(override_auth):
    """DELETE /alerts/{id} должен возвращать 501 Not Implemented."""
    alert_id = uuid.uuid4()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.delete(f"/alerts/{alert_id}")

    assert response.status_code == 501


# ---------------------------------------------------------------------------
# Тест 5: GET /projects/{project_id}/alerts/ — консистентный список
# ---------------------------------------------------------------------------

async def test_list_project_alerts_returns_list(override_auth):
    """GET /projects/{id}/alerts/ должен возвращать список (может быть пустым)."""
    project_id = uuid.uuid4()
    mock_alert = _make_mock_alert(project_id=project_id)

    with patch("routers.alert.AlertService") as mock_svc_cls:
        mock_svc = AsyncMock()
        mock_svc.list_by_project.return_value = [mock_alert]
        mock_svc_cls.return_value = mock_svc

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(f"/projects/{project_id}/alerts/")

    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert len(body) > 0
    # Проверяем наличие обязательных полей контракта
    alert_item = body[0]
    assert "id" in alert_item
    assert "status" in alert_item
    assert "title" in alert_item
    assert "threshold" in alert_item


# ---------------------------------------------------------------------------
# Тест 6: POST /projects/{project_id}/brands/ — валидация входных данных
# ---------------------------------------------------------------------------

async def test_create_brand_validation_error(override_auth):
    """POST /projects/{id}/brands/ с пустым name должен возвращать 422."""
    project_id = uuid.uuid4()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # name превышает max_length=256
        response = await client.post(
            f"/projects/{project_id}/brands/",
            json={"name": "x" * 300, "keywords": []},
        )

    assert response.status_code == 422
    body = response.json()
    # Проверяем формат validation error
    assert "fieldErrors" in body or "code" in body


# ---------------------------------------------------------------------------
# Тест 7: GET /ping — liveness check без авторизации
# ---------------------------------------------------------------------------

async def test_ping_no_auth():
    """GET /ping должен возвращать 200 без авторизации."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/ping")

    assert response.status_code == 200
    body = response.json()
    assert body.get("status") == "ok"


# ---------------------------------------------------------------------------
# Тест 8: GET /health — health endpoint без авторизации
# ---------------------------------------------------------------------------

async def test_health_endpoint_no_auth():
    """GET /health должен возвращать 200 без авторизации.

    Используем app.dependency_overrides для подмены get_health_check_service —
    это единственный надёжный способ изолировать FastAPI Depends от реальной БД,
    так как patch("services.health_check.HealthCheckService") не перехватывает
    уже привязанную ссылку в роутере.
    """
    mock_svc = AsyncMock()
    mock_svc.get_all_statuses.return_value = []

    # Переопределяем конкретную dependency вместо патча класса сервиса.
    # После теста восстанавливаем оригинальные зависимости приложения.
    app.dependency_overrides[get_health_check_service] = lambda: mock_svc
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/health")
    finally:
        app.dependency_overrides.pop(get_health_check_service, None)

    assert response.status_code == 200
