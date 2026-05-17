"""
Парсер новостей из RSS-источника (XML).
"""

import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from xml.etree.ElementTree import ParseError as XMLParseError

import defusedxml.ElementTree as ET
from decouple import config

from schemas.collector import CollectorResponse, NewsItem
from services.collector.base import HTTPClientError, fetch_with_retry

logger = logging.getLogger(__name__)

# URL RSS-источника по умолчанию (из переменной окружения)
RSS_SOURCE_URL = config("RSS_SOURCE_URL", default="http://rss-brandradar.ingress.prodcontest.com/rss.xml")


async def collect_rss_news(url: str | None = None, since: datetime | None = None) -> CollectorResponse:
    """
    Собирает новости из RSS-источника (XML парсинг).

    Args:
        url: URL RSS-ленты. Если не указан, используется RSS_SOURCE_URL из окружения.

    Returns:
        CollectorResponse с собранными новостями или описанием ошибки.
        Все ошибки обрабатываются внутри и возвращаются в поле error.
    """
    # Нормализуем since к UTC.
    # При since=None (первый запуск источника) возвращаем все элементы ленты —
    # ограничения по дате нет: RSS-лента и так ограничена конечным числом записей.
    if since is not None and since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)

    source_url = url or RSS_SOURCE_URL
    logger.debug("Начало парсинга RSS-источника: %s", source_url)

    # Загружаем XML с retry-логикой
    try:
        xml_content = await fetch_with_retry(source_url)
    except HTTPClientError as exc:
        error_msg = f"Ошибка загрузки RSS-источника: {exc}"
        logger.error(error_msg)
        return CollectorResponse(source="rss", items=[], error=error_msg)

    # Парсим XML с помощью ElementTree (защищённая версия).
    # defusedxml выбрасывает ValueError-наследников (DTDForbidden, EntitiesForbidden и т.д.)
    # для защиты от XXE-атак, поэтому ловим и ParseError, и ValueError.
    try:
        root = ET.fromstring(xml_content)
    except (XMLParseError, ValueError) as exc:
        error_msg = f"Ошибка парсинга XML: {exc}"
        logger.error(error_msg)
        return CollectorResponse(source="rss", items=[], error=error_msg)

    # Находим все элементы <item>
    items = root.findall(".//item")
    logger.debug("Найдено %d элементов в RSS: %s", len(items), source_url)

    news_items: list[NewsItem] = []

    # Обрабатываем каждый элемент <item>
    for item in items:
        try:
            # Извлекаем элементы из RSS
            title_elem = item.find("title")
            link_elem = item.find("link")
            guid_elem = item.find("guid")
            description_elem = item.find("description")
            pub_date_elem = item.find("pubDate")

            title = title_elem.text if title_elem is not None and title_elem.text else "Без заголовка"
            # Используем отдельное имя, чтобы не перезаписывать параметр функции `url`
            item_link = link_elem.text if link_elem is not None else None
            post_id = guid_elem.text if guid_elem is not None else None
            content = description_elem.text if description_elem is not None else ""

            # Если нет GUID — пробуем извлечь ID из URL статьи
            if not post_id and item_link:
                post_id = item_link.split("/post/")[-1].rstrip("/") if "/post/" in item_link else item_link

            if not post_id:
                logger.warning("Элемент без ID, пропускаем")
                continue

            # Парсим дату публикации
            published_at = None
            if pub_date_elem is not None and pub_date_elem.text:
                try:
                    # Сначала пытаемся RFC 822 (стандартный формат RSS)
                    published_at = parsedate_to_datetime(pub_date_elem.text)
                except (ValueError, TypeError):
                    try:
                        # Fallback на ISO 8601
                        dt = datetime.fromisoformat(pub_date_elem.text)
                        published_at = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
                    except (ValueError, TypeError) as exc:
                        logger.warning("Ошибка парсинга даты '%s': %s", pub_date_elem.text, exc)

            # Фильтруем по дате только если since задан (повторный запрос источника).
            # При since=None (первый запуск) собираем всё, что есть в ленте.
            if since is not None and published_at is not None:
                pub_utc = (
                    published_at.astimezone(timezone.utc)
                    if published_at.tzinfo
                    else published_at.replace(tzinfo=timezone.utc)
                )
                if pub_utc < since:
                    break

            # Создаём объект NewsItem с корректным URL
            news_item = NewsItem(
                id=post_id,
                source="rss",
                title=title,
                content=content,
                url=f"{"/".join(source_url.split("/")[:-1])}/post/{post_id}",
                published_at=published_at,
            )

            news_items.append(news_item)
            logger.debug("Добавлена статья: %s", title[:100])

        except Exception as exc:
            logger.error("Ошибка при обработке RSS элемента: %s", exc, exc_info=True)
            continue

    logger.info("RSS %s: спаршено %d новостей", source_url, len(news_items))

    return CollectorResponse(source="rss", items=news_items, error=None)
