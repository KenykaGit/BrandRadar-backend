"""
Unit-тесты для переходов состояний AlertStatus.

Проверяем бизнес-правила:
  - FIRED → ACKNOWLEDGED: допустимо
  - FIRED → RESOLVED: допустимо
  - ACKNOWLEDGED → RESOLVED: допустимо
  - RESOLVED → ACKNOWLEDGED: ЗАПРЕЩЕНО (InvalidStateTransition)
  - RESOLVED → RESOLVED: ЗАПРЕЩЕНО (InvalidStateTransition)

Тесты изолированы от БД — используют AsyncMock с мок-сессией.
Реализация использует атомарный UPDATE WHERE (без TOCTOU race condition):
rowcount > 0 означает успешный переход, rowcount == 0 — запрещённый или не найден.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from models.alerts import Alert, AlertStatus
from repositories.alert import AlertRepository, InvalidStateTransition


def _make_alert(status: AlertStatus) -> Alert:
    """Фабрика Alert с заданным статусом."""
    alert = MagicMock(spec=Alert)
    alert.id = uuid.uuid4()
    alert.project_id = uuid.uuid4()
    alert.status = status
    alert.title = "Test Alert"
    return alert


def _make_repo(alert: Alert | None, *, rowcount: int | None = None) -> AlertRepository:
    """Создаёт AlertRepository с мок-сессией для атомарного UPDATE паттерна.

    Parameters
    ----------
    alert:
        Алерт, возвращаемый get_by_id (используется как:
        1. fallback-чтение при rowcount=0 — для различения «не найден» vs «запрещённый переход»;
        2. refresh-чтение при rowcount=1 — возврат обновлённого объекта вызывающему коду).
    rowcount:
        Сколько строк затронул UPDATE. Если не задан, вычисляется автоматически:
        - None или RESOLVED → 0 (UPDATE WHERE status != RESOLVED не совпадёт)
        - всё остальное      → 1 (переход допустим)
    """
    if rowcount is None:
        if alert is None or alert.status == AlertStatus.RESOLVED:
            rowcount = 0
        else:
            rowcount = 1

    # Мок результата session.execute() — имитируем CursorResult
    execute_result = MagicMock()
    execute_result.rowcount = rowcount

    mock_session = AsyncMock()
    mock_session.execute = AsyncMock(return_value=execute_result)

    repo = AlertRepository(mock_session)
    # get_by_id вызывается дважды в реализации:
    #   при rowcount=0 — fallback для определения причины
    #   при rowcount=1 — fetch обновлённого объекта
    repo.get_by_id = AsyncMock(return_value=alert)
    return repo


# ---------------------------------------------------------------------------
# Тесты acknowledge()
# ---------------------------------------------------------------------------

async def test_acknowledge_fired_alert_succeeds():
    """FIRED → ACKNOWLEDGED должен быть допустимым переходом."""
    alert = _make_alert(AlertStatus.FIRED)
    repo = _make_repo(alert)

    result = await repo.acknowledge(alert.id)

    assert result is not None
    # UPDATE должен быть выполнен ровно один раз (не откатился из-за rowcount=0)
    repo.session.execute.assert_awaited_once()


async def test_acknowledge_acknowledged_alert_succeeds():
    """Повторный acknowledge уже подтверждённого алерта допустим (идемпотентен)."""
    alert = _make_alert(AlertStatus.ACKNOWLEDGED)
    repo = _make_repo(alert)

    result = await repo.acknowledge(alert.id)
    assert result is not None


async def test_acknowledge_resolved_alert_raises_invalid_transition():
    """RESOLVED → ACKNOWLEDGED должен быть ЗАПРЕЩЁН (InvalidStateTransition)."""
    alert = _make_alert(AlertStatus.RESOLVED)
    repo = _make_repo(alert)  # rowcount=0, get_by_id вернёт RESOLVED алерт

    with pytest.raises(InvalidStateTransition):
        await repo.acknowledge(alert.id)


async def test_acknowledge_nonexistent_alert_returns_none():
    """acknowledge несуществующего алерта должен вернуть None."""
    repo = _make_repo(alert=None)  # rowcount=0, get_by_id вернёт None

    result = await repo.acknowledge(uuid.uuid4())

    assert result is None


# ---------------------------------------------------------------------------
# Тесты resolve()
# ---------------------------------------------------------------------------

async def test_resolve_fired_alert_succeeds():
    """FIRED → RESOLVED должен быть допустимым переходом."""
    alert = _make_alert(AlertStatus.FIRED)
    repo = _make_repo(alert)

    result = await repo.resolve(alert.id)

    assert result is not None
    repo.session.execute.assert_awaited_once()


async def test_resolve_acknowledged_alert_succeeds():
    """ACKNOWLEDGED → RESOLVED должен быть допустимым переходом."""
    alert = _make_alert(AlertStatus.ACKNOWLEDGED)
    repo = _make_repo(alert)

    result = await repo.resolve(alert.id)

    assert result is not None


async def test_resolve_resolved_alert_raises_invalid_transition():
    """RESOLVED → RESOLVED должен быть ЗАПРЕЩЁН (InvalidStateTransition)."""
    alert = _make_alert(AlertStatus.RESOLVED)
    repo = _make_repo(alert)  # rowcount=0, get_by_id вернёт RESOLVED алерт

    with pytest.raises(InvalidStateTransition):
        await repo.resolve(alert.id)


async def test_resolve_nonexistent_alert_returns_none():
    """resolve несуществующего алерта должен вернуть None."""
    repo = _make_repo(alert=None)  # rowcount=0, get_by_id вернёт None

    result = await repo.resolve(uuid.uuid4())

    assert result is None


# ---------------------------------------------------------------------------
# Тест: полный жизненный цикл алерта
# ---------------------------------------------------------------------------

async def test_full_alert_lifecycle():
    """Проверяем полный цикл: FIRED → ACKNOWLEDGED → RESOLVED и защиту терминального состояния.

    Каждый шаг использует своё состояние мока, имитируя изменение статуса в БД.
    """
    alert_id = uuid.uuid4()

    # Шаг 1: алерт создан со статусом FIRED → acknowledge должен пройти (rowcount=1)
    alert_fired = _make_alert(AlertStatus.FIRED)
    alert_fired.id = alert_id
    repo = _make_repo(alert_fired, rowcount=1)

    acked = await repo.acknowledge(alert_id)
    assert acked is not None

    # Шаг 2: алерт теперь ACKNOWLEDGED → resolve должен пройти (rowcount=1)
    alert_acked = _make_alert(AlertStatus.ACKNOWLEDGED)
    alert_acked.id = alert_id
    repo2 = _make_repo(alert_acked, rowcount=1)

    resolved = await repo2.resolve(alert_id)
    assert resolved is not None

    # Шаг 3: алерт теперь RESOLVED → повторный acknowledge должен быть ЗАПРЕЩЁН (rowcount=0)
    alert_resolved = _make_alert(AlertStatus.RESOLVED)
    alert_resolved.id = alert_id
    repo3 = _make_repo(alert_resolved, rowcount=0)

    with pytest.raises(InvalidStateTransition):
        await repo3.acknowledge(alert_id)
