"""
Unit-тесты для services/spike_checker.py.

Стратегия тестирования:
- Не используем реальную БД — все зависимости мокируются через unittest.mock.
- Проверяем бизнес-логику: cooldown, фильтрацию порога, создание алертов.
- Тесты детерминированы и не зависят от окружения.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Sequence
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from models.alerts import AlertRule, AlertStatus
from models.mentions import Sentiment
from schemas.alert import AlertCreate
from services.spike_checker import check_spike_alerts


def _make_rule(
    *,
    threshold: int = 10,
    window_seconds: int = 3600,
    cooldown_seconds: int = 3600,
    sentiment_filter: Sentiment | None = None,
    last_fired_at: datetime | None = None,
    is_enabled: bool = True,
) -> AlertRule:
    """Фабрика AlertRule для тестов."""
    rule = MagicMock(spec=AlertRule)
    rule.id = uuid.uuid4()
    rule.threshold = threshold
    rule.window_seconds = window_seconds
    rule.cooldown_seconds = cooldown_seconds
    rule.sentiment_filter = sentiment_filter
    rule.last_fired_at = last_fired_at
    rule.is_enabled = is_enabled
    return rule


def _make_brand(project_id: uuid.UUID | None = None) -> MagicMock:
    """Фабрика Brand для тестов."""
    brand = MagicMock()
    brand.id = uuid.uuid4()
    brand.name = "TestBrand"
    brand.project_id = project_id or uuid.uuid4()
    return brand


# ---------------------------------------------------------------------------
# Вспомогательный контекст-менеджер для мокирования session.execute()
# ---------------------------------------------------------------------------

class _FakeSession:
    """Минимальный мок AsyncSession для spike_checker."""

    def __init__(self, brand: MagicMock | None):
        self._brand = brand
        # execute возвращает объект с scalar_one_or_none()
        self.execute = AsyncMock(side_effect=self._execute)

    async def _execute(self, stmt):
        result = MagicMock()
        result.scalar_one_or_none.return_value = self._brand
        return result


# ---------------------------------------------------------------------------
# Тест 1: бренд не найден → возвращаем пустой список
# ---------------------------------------------------------------------------

async def test_check_spike_no_brand_returns_empty():
    """Если бренд не найден, spike_checker должен вернуть []."""
    session = _FakeSession(brand=None)
    brand_id = uuid.uuid4()

    result = await check_spike_alerts(brand_id, session)

    assert result == []


# ---------------------------------------------------------------------------
# Тест 2: нет активных правил → возвращаем пустой список
# ---------------------------------------------------------------------------

async def test_check_spike_no_rules_returns_empty():
    """Если у бренда нет активных правил, spike_checker должен вернуть []."""
    brand = _make_brand()
    session = _FakeSession(brand=brand)

    with patch("services.spike_checker.AlertRuleRepository") as mock_rule_repo_cls:
        mock_rule_repo = AsyncMock()
        mock_rule_repo.list_by_brand.return_value = []
        mock_rule_repo_cls.return_value = mock_rule_repo

        result = await check_spike_alerts(brand.id, session)

    assert result == []


# ---------------------------------------------------------------------------
# Тест 3: количество упоминаний ниже порога → алерт НЕ создаётся
# ---------------------------------------------------------------------------

async def test_check_spike_below_threshold_no_alert():
    """Если count < threshold, алерт не должен создаваться."""
    brand = _make_brand()
    session = _FakeSession(brand=brand)
    rule = _make_rule(threshold=10)

    with (
        patch("services.spike_checker.AlertRuleRepository") as mock_rule_repo_cls,
        patch("services.spike_checker.MentionRepository") as mock_mention_repo_cls,
        patch("services.spike_checker.AlertRepository") as mock_alert_repo_cls,
    ):
        mock_rule_repo = AsyncMock()
        mock_rule_repo.list_by_brand.return_value = [rule]
        mock_rule_repo_cls.return_value = mock_rule_repo

        mock_mention_repo = AsyncMock()
        # 9 упоминаний — ниже порога 10
        mock_mention_repo.count_in_window.return_value = 9
        mock_mention_repo_cls.return_value = mock_mention_repo

        mock_alert_repo = AsyncMock()
        mock_alert_repo_cls.return_value = mock_alert_repo

        result = await check_spike_alerts(brand.id, session)

    assert result == []
    mock_alert_repo.create.assert_not_awaited()


# ---------------------------------------------------------------------------
# Тест 4: count >= threshold, cooldown не истёк → алерт НЕ создаётся
# ---------------------------------------------------------------------------

async def test_check_spike_in_cooldown_no_alert():
    """Если count >= threshold, но cooldown не истёк, алерт не должен создаваться."""
    brand = _make_brand()
    session = _FakeSession(brand=brand)
    rule = _make_rule(threshold=5, cooldown_seconds=3600)

    with (
        patch("services.spike_checker.AlertRuleRepository") as mock_rule_repo_cls,
        patch("services.spike_checker.MentionRepository") as mock_mention_repo_cls,
        patch("services.spike_checker.AlertRepository") as mock_alert_repo_cls,
    ):
        mock_rule_repo = AsyncMock()
        mock_rule_repo.list_by_brand.return_value = [rule]
        # Атомарное обновление вернуло False — cooldown не истёк
        mock_rule_repo.touch_last_fired_if_cooldown_expired.return_value = False
        mock_rule_repo_cls.return_value = mock_rule_repo

        mock_mention_repo = AsyncMock()
        # 15 упоминаний — выше порога 5
        mock_mention_repo.count_in_window.return_value = 15
        mock_mention_repo_cls.return_value = mock_mention_repo

        mock_alert_repo = AsyncMock()
        mock_alert_repo_cls.return_value = mock_alert_repo

        result = await check_spike_alerts(brand.id, session)

    assert result == []
    mock_alert_repo.create.assert_not_awaited()


# ---------------------------------------------------------------------------
# Тест 5: count >= threshold, cooldown истёк → алерт СОЗДАЁТСЯ
# ---------------------------------------------------------------------------

async def test_check_spike_above_threshold_creates_alert():
    """Если count >= threshold и cooldown истёк, spike_checker должен создать алерт."""
    brand = _make_brand()
    session = _FakeSession(brand=brand)
    rule = _make_rule(threshold=5, window_seconds=600, cooldown_seconds=3600)

    # Создаём мок объекта Alert
    mock_alert = MagicMock()
    mock_alert.id = uuid.uuid4()
    mock_alert.title = f"Всплеск упоминаний: {brand.name}"

    with (
        patch("services.spike_checker.AlertRuleRepository") as mock_rule_repo_cls,
        patch("services.spike_checker.MentionRepository") as mock_mention_repo_cls,
        patch("services.spike_checker.AlertRepository") as mock_alert_repo_cls,
        patch("services.spike_checker.publish", new_callable=AsyncMock),
        patch("services.spike_checker.log_alert_event", new_callable=AsyncMock),
    ):
        mock_rule_repo = AsyncMock()
        mock_rule_repo.list_by_brand.return_value = [rule]
        # Cooldown истёк — обновление прошло успешно
        mock_rule_repo.touch_last_fired_if_cooldown_expired.return_value = True
        mock_rule_repo_cls.return_value = mock_rule_repo

        mock_mention_repo = AsyncMock()
        # 20 упоминаний — выше порога 5
        mock_mention_repo.count_in_window.return_value = 20
        mock_mention_repo_cls.return_value = mock_mention_repo

        mock_alert_repo = AsyncMock()
        mock_alert_repo.create.return_value = mock_alert
        mock_alert_repo_cls.return_value = mock_alert_repo

        result = await check_spike_alerts(brand.id, session)

    # Алерт должен быть создан
    assert len(result) == 1
    mock_alert_repo.create.assert_awaited_once()


# ---------------------------------------------------------------------------
# Тест 6: некорректный sentiment_filter в БД → правило пропускается
# ---------------------------------------------------------------------------

async def test_check_spike_invalid_sentiment_skips_rule():
    """Правило с некорректным sentiment_filter должно быть пропущено без краша."""
    brand = _make_brand()
    session = _FakeSession(brand=brand)
    rule = _make_rule(threshold=5)

    # Имитируем некорректный значение ENUM, у которого нет .value
    bad_sentiment = MagicMock()
    bad_sentiment.value = "INVALID_SENTIMENT_XYZ"
    rule.sentiment_filter = bad_sentiment

    with (
        patch("services.spike_checker.AlertRuleRepository") as mock_rule_repo_cls,
        patch("services.spike_checker.MentionRepository") as mock_mention_repo_cls,
        patch("services.spike_checker.AlertRepository") as mock_alert_repo_cls,
    ):
        mock_rule_repo = AsyncMock()
        mock_rule_repo.list_by_brand.return_value = [rule]
        mock_rule_repo_cls.return_value = mock_rule_repo

        mock_mention_repo = AsyncMock()
        mock_mention_repo.count_in_window.return_value = 20
        mock_mention_repo_cls.return_value = mock_mention_repo

        mock_alert_repo = AsyncMock()
        mock_alert_repo_cls.return_value = mock_alert_repo

        # Не должно выбросить исключение
        result = await check_spike_alerts(brand.id, session)

    assert result == []
    mock_alert_repo.create.assert_not_awaited()


# ---------------------------------------------------------------------------
# Тест 7: два правила, одно ниже порога, одно выше → один алерт
# ---------------------------------------------------------------------------

async def test_check_spike_two_rules_one_fires():
    """Из двух правил только то, у которого count >= threshold, создаёт алерт."""
    brand = _make_brand()
    session = _FakeSession(brand=brand)

    rule_low = _make_rule(threshold=100)   # порог 100 — не сработает
    rule_high = _make_rule(threshold=5)    # порог 5 — сработает

    mock_alert = MagicMock()
    mock_alert.id = uuid.uuid4()
    mock_alert.title = "Всплеск упоминаний"

    with (
        patch("services.spike_checker.AlertRuleRepository") as mock_rule_repo_cls,
        patch("services.spike_checker.MentionRepository") as mock_mention_repo_cls,
        patch("services.spike_checker.AlertRepository") as mock_alert_repo_cls,
        patch("services.spike_checker.publish", new_callable=AsyncMock),
        patch("services.spike_checker.log_alert_event", new_callable=AsyncMock),
    ):
        mock_rule_repo = AsyncMock()
        mock_rule_repo.list_by_brand.return_value = [rule_low, rule_high]
        mock_rule_repo.touch_last_fired_if_cooldown_expired.return_value = True
        mock_rule_repo_cls.return_value = mock_rule_repo

        mock_mention_repo = AsyncMock()
        # 20 упоминаний: выше порога 5, но ниже порога 100
        mock_mention_repo.count_in_window.return_value = 20
        mock_mention_repo_cls.return_value = mock_mention_repo

        mock_alert_repo = AsyncMock()
        mock_alert_repo.create.return_value = mock_alert
        mock_alert_repo_cls.return_value = mock_alert_repo

        result = await check_spike_alerts(brand.id, session)

    # Только одно правило (rule_high) создаёт алерт
    assert len(result) == 1
    mock_alert_repo.create.assert_awaited_once()
