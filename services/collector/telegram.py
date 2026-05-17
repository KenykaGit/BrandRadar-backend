"""
Парсер новостей из Telegram-канала через MTProto API (Telethon).

Канал передаётся параметром — его идентификатор хранится в БД
в поле Source.config["channel"]. Один Source = один Telegram-канал.

Авторизация (переменные среды, один раз на всё приложение):
    TELEGRAM_API_ID           — обязательно, числовой API ID (my.telegram.org/apps)
    TELEGRAM_API_HASH         — обязательно, строковый API Hash
    TELEGRAM_BOT_TOKEN        — предпочтительный способ авторизации для деплоя.
                                Не требует интерактивного ввода и session-файла.
                                Боты читают публичные каналы и приватные каналы,
                                в которых они являются участниками.
    TELEGRAM_SESSION_STRING   — base64-строка Telethon user-сессии.
                                Используется, если TELEGRAM_BOT_TOKEN не задан.
                                Если не задана — используется файловая сессия
                                'telegram_collector.session' (требует однократной
                                интерактивной авторизации при первом запуске).
"""

import logging
from datetime import datetime, timezone
from typing import Optional

from decouple import UndefinedValueError, config
from telethon import TelegramClient
from telethon.errors import (
    ChannelPrivateError,
    FloodWaitError,
    UsernameInvalidError,
    UsernameNotOccupiedError,
)
from telethon.sessions import StringSession
from telethon.tl.types import Message, MessageMediaDocument, MessageMediaPhoto

from schemas.collector import CollectorResponse, NewsItem

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Загрузка конфигурации авторизации
# ---------------------------------------------------------------------------


def _load_required_env(name: str) -> str:
    """
    Загружает обязательную переменную среды.

    Raises:
        RuntimeError: если переменная не задана или пуста
    """
    try:
        value = config(name)
    except UndefinedValueError as exc:
        raise RuntimeError(
            f"Обязательная переменная среды '{name}' не задана. "
            "Убедитесь, что она присутствует в .env или в переменных окружения."
        ) from exc

    if not value or not value.strip():
        raise RuntimeError(f"Переменная среды '{name}' задана, но пуста.")
    return value.strip()


# ---------------------------------------------------------------------------
# Построение клиента
# ---------------------------------------------------------------------------


def _build_client(
    api_id: int,
    api_hash: str,
    bot_token: Optional[str],
    session_string: Optional[str],
) -> tuple[TelegramClient, Optional[str]]:
    """
    Создаёт экземпляр TelegramClient и возвращает bot_token для авторизации.

    Порядок выбора метода (от предпочтительного к запасному):
        1. bot_token — лучший вариант для продакшена/CI.
           Не требует session-файла, интерактивного ввода.
        2. session_string — user-авторизация через StringSession.
        3. Файловая сессия 'telegram_collector.session'.

    Args:
        api_id:        API ID из my.telegram.org
        api_hash:      API Hash из my.telegram.org
        bot_token:     Telegram Bot Token (необязательно)
        session_string: Encoded session string (необязательно)

    Returns:
        Кортеж (не подключённый TelegramClient, effective_bot_token или None)
    """
    if bot_token:
        # Анонимная in-memory сессия — не создаёт файлов на диске
        session = StringSession()
        logger.debug("Режим авторизации: bot-токен (TELEGRAM_BOT_TOKEN).")
        return TelegramClient(session, api_id, api_hash), bot_token

    if session_string:
        session = StringSession(session_string)
        logger.debug("Режим авторизации: StringSession (TELEGRAM_SESSION_STRING).")
    else:
        # Файловая сессия — создаётся 'telegram_collector.session' в CWD
        session = "telegram_collector"
        logger.debug(
            "Режим авторизации: файловая сессия 'telegram_collector.session'. "
            "При первом запуске потребуется интерактивная авторизация."
        )

    return TelegramClient(session, api_id, api_hash), None


# ---------------------------------------------------------------------------
# Вспомогательные функции обработки сообщений
# ---------------------------------------------------------------------------


def _extract_text(message: Message) -> Optional[str]:
    """
    Извлекает текстовое содержимое из объекта Message.

    Telethon унифицирует текст поста и подпись к медиа в атрибуте message.
    Возвращает None, если текст пустой или состоит из пробелов.
    """
    raw: Optional[str] = message.message
    if not raw or not raw.strip():
        return None
    splitted = raw.split("\n\n")
    if splitted[-1].startswith("Источник"):
        raw = "\n\n".join(splitted[:-1])
    return raw.strip()


def _make_url(channel: str, message_id: int) -> Optional[str]:
    """
    Формирует прямую ссылку на сообщение в публичном канале.

    Числовые ID (отрицательные) не образуют публичный URL — возвращаем None.

    Args:
        channel:    username или строковый числовой ID
        message_id: числовой ID сообщения

    Returns:
        URL вида 'https://t.me/<channel>/<message_id>' или None
    """
    if channel.lstrip("-").isdigit():
        return None
    return f"https://t.me/{channel.lstrip('@')}/{message_id}"


def _split_title_content(text: str) -> tuple[str, str]:
    """
    Разделяет текст на заголовок (первая непустая строка) и содержимое.

    Args:
        text: полный текст сообщения

    Returns:
        Кортеж (title, content)
    """
    lines = text.split("\n")
    title_index = 0
    for i, line in enumerate(lines):
        if line.strip():
            title_index = i
            break

    title = lines[title_index].strip()
    content = "\n".join(lines[title_index + 1 :]).strip()
    return title, content


def _normalize_date(dt: Optional[datetime]) -> Optional[datetime]:
    """
    Приводит дату к timezone-aware UTC.

    Telethon возвращает naive datetime в UTC. Нормализуем к aware для
    корректного сравнения в остальной системе.
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


# ---------------------------------------------------------------------------
# Публичный API коллектора
# ---------------------------------------------------------------------------


async def collect_telegram_news(
    channel: str,
    since: Optional[datetime] = None,
) -> CollectorResponse:
    """
    Собирает сообщения из Telegram-канала через MTProto API (Telethon).

    Args:
        channel: username канала (без @) или числовой ID.
        since:   собирать только сообщения новее этой даты.
                 None — собрать всё (первый запуск).

    Returns:
        CollectorResponse со списком новостей или описанием ошибки.
    """
    logger.info(
        "Начало парсинга канала '%s' (since=%s)",
        channel,
        since.date() if since else "начало",
    )

    # --- Загрузка конфигурации авторизации ---
    try:
        api_id_raw: str = _load_required_env("TELEGRAM_API_ID")
        api_hash: str = _load_required_env("TELEGRAM_API_HASH")
    except RuntimeError as exc:
        logger.error(str(exc))
        return CollectorResponse(source="telegram", items=[], error=str(exc))

    try:
        api_id = int(api_id_raw)
    except ValueError:
        error_msg = f"TELEGRAM_API_ID должен быть целым числом, получено: '{api_id_raw}'"
        logger.error(error_msg)
        return CollectorResponse(source="telegram", items=[], error=error_msg)

    # Метод авторизации: bot-токен предпочтительнее session-строки
    bot_token: Optional[str] = config("TELEGRAM_BOT_TOKEN", default=None) or None
    session_string: Optional[str] = config("TELEGRAM_SESSION_STRING", default=None) or None

    client, effective_bot_token = _build_client(api_id, api_hash, bot_token, session_string)
    news_items: list[NewsItem] = []

    try:
        # start() — потокобезопасный способ подключения и авторизации.
        # bot_token=None → использует существующую сессию (StringSession или файловую).
        await client.start(bot_token=effective_bot_token)

        if not await client.is_user_authorized():
            error_msg = (
                "Telethon-клиент не авторизован. "
                "Задайте TELEGRAM_BOT_TOKEN (рекомендуется) или TELEGRAM_SESSION_STRING."
            )
            logger.error(error_msg)
            return CollectorResponse(source="telegram", items=[], error=error_msg)

        if since:
            # Собираем только новые сообщения — передаём дату в Telethon.
            # reverse=True: от старых к новым начиная с since.
            # limit=None безопасен здесь: Telethon возвращает только сообщения новее since,
            # что ограничивает выборку временным окном (обычно несколько сотен записей).
            iter_kwargs: dict = {"reverse": True, "offset_date": since, "limit": None}
            logger.info("Режим: новые сообщения с %s", since.date())
        else:
            # Первый запуск без опорной даты — загружаем все доступные сообщения.
            # reverse=True: от самых старых к новым, чтобы хронология в БД была корректной.
            # limit=None: без ограничений; Telethon пагинирует автоматически.
            iter_kwargs = {"reverse": True, "limit": None}
            logger.info("Режим: первый запуск, загружаем все сообщения канала")

        async for message in client.iter_messages(channel, **iter_kwargs):
            # Пропускаем сервисные сообщения (вступления, уведомления и т.д.)
            if not isinstance(message, Message):
                continue

            text = _extract_text(message)
            if not text:
                logger.debug(f"[{channel}] Сообщение {message.id}: пустой текст, пропускаем")
                continue

            title, content = _split_title_content(text)
            published_at = _normalize_date(message.date)
            url = _make_url(str(channel), message.id)

            has_media = isinstance(message.media, (MessageMediaPhoto, MessageMediaDocument))
            logger.debug(f"[{channel}] Сообщение {message.id}: " f"title='{title[:60]}', media={has_media}")

            news_items.append(
                NewsItem(
                    id=str(message.id),
                    source="telegram",
                    title=title,
                    content=content,
                    url=url,
                    published_at=published_at,
                )
            )

    except FloodWaitError as exc:
        # Telegram устанавливает rate-limit — возвращаем частичный результат
        error_msg = f"[{channel}] FloodWait: Telegram просит подождать {exc.seconds} сек"
        logger.warning(error_msg)
        return CollectorResponse(source="telegram", items=news_items, error=error_msg)

    except (ChannelPrivateError, UsernameInvalidError, UsernameNotOccupiedError) as exc:
        error_msg = f"[{channel}] Ошибка доступа к каналу: {exc}"
        logger.error(error_msg)
        return CollectorResponse(source="telegram", items=[], error=error_msg)

    except Exception as exc:
        error_msg = f"[{channel}] Непредвиденная ошибка: {exc}"
        logger.error(error_msg, exc_info=True)
        return CollectorResponse(source="telegram", items=news_items, error=error_msg)

    finally:
        # Клиент всегда должен быть корректно отключён
        await client.disconnect()
        logger.debug(f"[{channel}] Telethon-клиент отключён")

    logger.info(f"[{channel}] Получено {len(news_items)} сообщений")
    return CollectorResponse(source="telegram", items=news_items, error=None)
