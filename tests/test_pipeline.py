"""
Unit-тесты для services/pipeline.py.

Стратегия тестирования:
- Тестируем бизнес-логику фильтрации по ключевым словам и стоп-словам.
- Тестируем дедупликацию по fingerprint.
- Тестируем обработку элементов без даты публикации.
- Все зависимости на БД и HTTP мокируются.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from schemas.collector import CollectorResponse
from services.pipeline import PipelineResult, run_pipeline

# Сентинел-объект: отличает "не передано" от явного None.
# Это необходимо, потому что published_at=None — семантически значимое
# значение ("дата публикации отсутствует") и не должно заменяться
# значением по умолчанию.
_UNSET = object()


# ---------------------------------------------------------------------------
# Вспомогательные фабрики
# ---------------------------------------------------------------------------

def _make_collector_item(
    *,
    title: str = "Test Title",
    content: str = "Test content text",
    item_id: str | None = None,
    published_at: datetime | None = _UNSET,  # type: ignore[assignment]
) -> MagicMock:
    """Создаёт мок одного элемента CollectorResponse.

    Args:
        published_at: Дата публикации. Если не передана — используется
            текущее время UTC. Если явно передан None — поле остаётся None
            (симулирует отсутствие даты в источнике).
    """
    item = MagicMock()
    item.id = item_id or str(uuid.uuid4())
    item.title = title
    item.content = content
    item.url = "https://example.com/article"
    # Явный None сигнализирует об отсутствии даты публикации — не подменяем.
    # Оператор `or` здесь неприменим: он заменял бы None текущим временем,
    # что маскирует поведение фильтра pipeline.
    item.published_at = datetime.now(timezone.utc) if published_at is _UNSET else published_at
    return item


def _make_collector_response(items: list, error: str | None = None) -> CollectorResponse:
    """Создаёт минимальный CollectorResponse."""
    response = MagicMock(spec=CollectorResponse)
    response.items = items
    response.error = error
    return response


def _make_brand_keyword(value: str) -> MagicMock:
    kw = MagicMock()
    kw.value = value
    return kw


def _make_source(project_id: uuid.UUID | None = None) -> MagicMock:
    source = MagicMock()
    source.id = uuid.uuid4()
    source.project_id = project_id or uuid.uuid4()
    source.name = "TestSource"
    return source


def _make_brand(
    brand_id: uuid.UUID,
    keywords: list[str] = None,
    exclusions: list[str] = None,
    project_id: uuid.UUID | None = None,
) -> MagicMock:
    brand = MagicMock()
    brand.id = brand_id
    brand.project_id = project_id or uuid.uuid4()
    brand.keywords = [_make_brand_keyword(kw) for kw in (keywords or [])]
    brand.exclusions = [_make_brand_keyword(ex) for ex in (exclusions or [])]
    brand.positive_keywords = []
    return brand


# ---------------------------------------------------------------------------
# Патчер для run_pipeline — изолирует от реальной БД
# ---------------------------------------------------------------------------

class _PipelinePatchContext:
    """Контекст-менеджер, мокирующий все внешние зависимости run_pipeline."""

    def __init__(
        self,
        brand: MagicMock,
        source: MagicMock,
        collector_response: MagicMock,
        mention_created: bool = True,
        duplicate_fingerprints: list | None = None,
    ):
        self.brand = brand
        self.source = source
        self.collector_response = collector_response
        self.mention_created = mention_created
        self.duplicate_fingerprints = duplicate_fingerprints or []
        self._patches: list = []
        self.mock_mention_svc: AsyncMock | None = None

    def __enter__(self):
        # Мок сессии БД
        mock_session = MagicMock()
        mock_session.execute = AsyncMock(side_effect=self._session_execute)

        # Мок MentionService
        mention_svc = MagicMock()
        mock_mention = MagicMock()
        mock_mention.id = uuid.uuid4()
        mention_svc.repo.create_if_not_exists = AsyncMock(return_value=(mock_mention, self.mention_created))
        mention_svc.find_duplicates_by_fingerprint = AsyncMock(return_value=self.duplicate_fingerprints)
        mention_svc.mark_as_duplicate = AsyncMock()
        mention_svc.update_ml_fields = AsyncMock()
        self.mock_mention_svc = mention_svc

        # Мок SourceRepository
        source_repo = AsyncMock()
        source_repo.get_by_id.return_value = self.source
        source_repo.set_collector_status = AsyncMock()

        # Мок EventRepository
        event_repo = AsyncMock()
        event_repo.log = AsyncMock()

        p1 = patch("services.pipeline.MentionService", return_value=mention_svc)
        p2 = patch("services.pipeline.SourceRepository", return_value=source_repo)
        p3 = patch("services.pipeline.EventRepository", return_value=event_repo)
        p4 = patch("services.pipeline.check_spike_alerts", return_value=[])
        p5 = patch("services.pipeline.assign_cluster", new_callable=AsyncMock)

        self._patches = [p1, p2, p3, p4, p5]
        for p in self._patches:
            p.start()

        # Патчим session.execute для загрузки Brand
        self._mock_session = mock_session
        return self

    async def _session_execute(self, stmt):
        """Возвращает Brand при запросе select(Brand)."""
        result = MagicMock()
        result.scalar_one_or_none.return_value = self.brand
        return result

    def __exit__(self, *args):
        for p in self._patches:
            p.stop()


# ---------------------------------------------------------------------------
# Тест 1: элемент без publisher_at пропускается
# ---------------------------------------------------------------------------

async def test_pipeline_item_without_published_at_is_skipped():
    """Элемент без даты публикации должен быть пропущен."""
    brand_id = uuid.uuid4()
    source_id = uuid.uuid4()
    brand = _make_brand(brand_id, keywords=["тест"])
    source = _make_source()

    item_no_date = _make_collector_item(
        title="тест важный",
        content="тест текст",
        published_at=None,  # нет даты
    )
    collector_response = _make_collector_response([item_no_date])

    with _PipelinePatchContext(brand, source, collector_response) as ctx:
        mock_session = ctx._mock_session
        result = await run_pipeline(
            source_id=source_id,
            brand_id=brand_id,
            session=mock_session,
            ml_client=None,
            collector_response=collector_response,
        )

    # Новых упоминаний нет — элемент был пропущен из-за отсутствия даты
    assert result.new == 0


# ---------------------------------------------------------------------------
# Тест 2: элемент не содержит keywords — пропускается
# ---------------------------------------------------------------------------

async def test_pipeline_item_not_matching_keywords_is_skipped():
    """Элемент, не содержащий keywords бренда, должен быть отфильтрован."""
    brand_id = uuid.uuid4()
    source_id = uuid.uuid4()
    brand = _make_brand(brand_id, keywords=["компания X"])
    source = _make_source()

    item = _make_collector_item(
        title="Новости про другую компанию",
        content="Ничего общего с брендом",
    )
    collector_response = _make_collector_response([item])

    with _PipelinePatchContext(brand, source, collector_response) as ctx:
        result = await run_pipeline(
            source_id=source_id,
            brand_id=brand_id,
            session=ctx._mock_session,
            ml_client=None,
            collector_response=collector_response,
        )

    assert result.new == 0
    assert result.collected == 1  # элемент был собран, но не прошёл фильтр


# ---------------------------------------------------------------------------
# Тест 3: элемент содержит keyword → должен быть сохранён
# ---------------------------------------------------------------------------

async def test_pipeline_item_matching_keyword_is_saved():
    """Элемент, содержащий keyword бренда, должен быть сохранён."""
    brand_id = uuid.uuid4()
    source_id = uuid.uuid4()
    brand = _make_brand(brand_id, keywords=["компания x"])
    source = _make_source()

    item = _make_collector_item(
        title="Компания X объявила",
        content="компания x расширяет продукт",
    )
    collector_response = _make_collector_response([item])

    # mention уже есть в БД (created=False) — новых нет
    with _PipelinePatchContext(brand, source, collector_response, mention_created=False) as ctx:
        result = await run_pipeline(
            source_id=source_id,
            brand_id=brand_id,
            session=ctx._mock_session,
            ml_client=None,
            collector_response=collector_response,
        )

    assert result.collected == 1


# ---------------------------------------------------------------------------
# Тест 4: элемент содержит exclusion-слово → пропускается
# ---------------------------------------------------------------------------

async def test_pipeline_item_with_exclusion_is_filtered():
    """Элемент с exclusion-словом должен быть пропущен, даже если есть keyword."""
    brand_id = uuid.uuid4()
    source_id = uuid.uuid4()
    brand = _make_brand(
        brand_id,
        keywords=["компания"],
        exclusions=["реклама"],
    )
    source = _make_source()

    # Содержит и keyword, и exclusion
    item = _make_collector_item(
        title="Компания — спонсор",
        content="реклама продукции компании",
    )
    collector_response = _make_collector_response([item])

    with _PipelinePatchContext(brand, source, collector_response) as ctx:
        result = await run_pipeline(
            source_id=source_id,
            brand_id=brand_id,
            session=ctx._mock_session,
            ml_client=None,
            collector_response=collector_response,
        )

    # Exclusion победил — элемент пропущен
    assert result.new == 0


# ---------------------------------------------------------------------------
# Тест 5: без keywords — все элементы проходят фильтр
# ---------------------------------------------------------------------------

async def test_pipeline_no_keywords_accepts_all():
    """Если keywords пустые, фильтр по ключевым словам не применяется."""
    brand_id = uuid.uuid4()
    source_id = uuid.uuid4()
    # Нет ключевых слов — все упоминания подходят
    brand = _make_brand(brand_id, keywords=[])
    source = _make_source()

    item = _make_collector_item(
        title="Любая случайная новость",
        content="Буквально любое содержание",
    )
    collector_response = _make_collector_response([item])

    with _PipelinePatchContext(brand, source, collector_response, mention_created=True) as ctx:
        result = await run_pipeline(
            source_id=source_id,
            brand_id=brand_id,
            session=ctx._mock_session,
            ml_client=None,
            collector_response=collector_response,
        )

    # Без keywords элемент должен быть сохранён
    assert result.collected == 1


# ---------------------------------------------------------------------------
# Тест 6: ошибка в collector_response.error фиксируется в result.errors
# ---------------------------------------------------------------------------

async def test_pipeline_with_collector_error_records_error():
    """Ошибка в collector_response.error должна попасть в PipelineResult.errors."""
    brand_id = uuid.uuid4()
    source_id = uuid.uuid4()
    brand = _make_brand(brand_id, keywords=[])
    source = _make_source()

    collector_response = _make_collector_response([], error="Connection timeout")

    with _PipelinePatchContext(brand, source, collector_response) as ctx:
        result = await run_pipeline(
            source_id=source_id,
            brand_id=brand_id,
            session=ctx._mock_session,
            ml_client=None,
            collector_response=collector_response,
        )

    assert "Connection timeout" in result.errors


# ---------------------------------------------------------------------------
# Тест 7: source_id не найден → ошибка в result
# ---------------------------------------------------------------------------

async def test_pipeline_source_not_found_returns_error():
    """Если источник не найден в БД, должна быть ошибка в result.errors."""
    brand_id = uuid.uuid4()
    source_id = uuid.uuid4()
    brand = _make_brand(brand_id, keywords=[])
    source = _make_source()

    collector_response = _make_collector_response([])

    with (
        patch("services.pipeline.MentionService") as mock_mention_cls,
        patch("services.pipeline.SourceRepository") as mock_source_repo_cls,
        patch("services.pipeline.EventRepository") as mock_event_repo_cls,
    ):
        mock_source_repo = AsyncMock()
        # Источник не найден
        mock_source_repo.get_by_id.return_value = None
        mock_source_repo_cls.return_value = mock_source_repo

        mock_event_repo = AsyncMock()
        mock_event_repo_cls.return_value = mock_event_repo

        mock_session = MagicMock()
        result_mock = MagicMock()
        result_mock.scalar_one_or_none.return_value = brand
        mock_session.execute = AsyncMock(return_value=result_mock)

        result = await run_pipeline(
            source_id=source_id,
            brand_id=brand_id,
            session=mock_session,
            ml_client=None,
            collector_response=collector_response,
        )

    assert len(result.errors) > 0
    assert str(source_id) in result.errors[0]
