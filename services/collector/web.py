"""
Парсер новостей с веб-источника (HTML).
"""

import logging
import re
from datetime import datetime, timedelta
from typing import Optional

from bs4 import BeautifulSoup
from decouple import config

from schemas.collector import CollectorResponse, NewsItem
from services.collector.base import HTTPClientError, fetch_with_retry

logger = logging.getLogger(__name__)

# URL источника новостей (из переменной окружения)
WEB_SOURCE_URL = config("WEB_SOURCE_URL", default="http://web-brandradar.ingress.prodcontest.com")


async def collect_web_news(
    url: str | None = None, since: datetime = datetime.now() - timedelta(days=1)
) -> CollectorResponse:
    """
    Собирает новости из веб-источника (HTML парсинг).

    Данные (заголовок, превью, дата) берутся прямо с листинга —
    без загрузки каждой статьи отдельно.

    Args:
        url: Base URL источника. Если не указан — берётся из WEB_SOURCE_URL env var.

    Returns:
        CollectorResponse с собранными новостями или описанием ошибки.
        Все ошибки обрабатываются внутри и возвращаются в поле error.
    """
    base_url = (url or WEB_SOURCE_URL).rstrip("/")
    logger.debug("Начало парсинга веб-источника: %s", base_url)

    try:
        html_content = await fetch_with_retry(base_url)
    except HTTPClientError as exc:
        error_msg = f"Ошибка загрузки веб-источника: {exc}"
        logger.error(error_msg)
        return CollectorResponse(source="web", items=[], error=error_msg)

    soup = BeautifulSoup(html_content, "html.parser")
    articles = soup.find_all("article")
    logger.debug("Найдено %d статей на %s", len(articles), base_url)

    news_items: list[NewsItem] = []

    for article in articles:
        try:
            title_tag = article.find("h2")
            if not title_tag:
                continue

            link_tag = title_tag.find("a")
            if not link_tag:
                continue

            title = link_tag.get_text(strip=True)
            article_path = link_tag.get("href")

            if not article_path:
                continue

            post_id: Optional[str] = None
            if "/post/" in article_path:
                post_id = article_path.split("/post/")[-1].rstrip("/")

            if not post_id:
                logger.warning("Не удалось извлечь ID из URL: %s", article_path)
                continue

            # Превью контента уже есть на листинге — используем его
            content_tag = article.find("p")
            content = content_tag.get_text(strip=True) if content_tag else ""

            published_at: Optional[datetime] = None
            meta_tag = article.find("div", class_="meta")
            if meta_tag:
                meta_text = meta_tag.get_text(strip=True)
                date_match = re.search(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:\d{2})?)?", meta_text)
                if date_match:
                    try:
                        published_at = datetime.fromisoformat(date_match.group())
                    except (ValueError, TypeError) as exc:
                        logger.warning("Ошибка парсинга даты: %s", exc)

            if published_at < since:
                break

            news_items.append(
                NewsItem(
                    id=post_id,
                    source="web",
                    title=title,
                    content=content,
                    url=base_url + article_path,
                    published_at=published_at,
                )
            )

        except Exception as exc:
            logger.error("Ошибка при обработке статьи: %s", exc, exc_info=True)
            continue

    logger.info("WEB %s: спаршено %d новостей", base_url, len(news_items))
    return CollectorResponse(source="web", items=news_items, error=None)
