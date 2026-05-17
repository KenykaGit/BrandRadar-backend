"""Точка входа collector-worker процесса.

Worker запускается в отдельном Docker-контейнере и исполняет только
планировщик сбора данных (scheduler_loop) — без HTTP API.

Преимущества изоляции:
  - Тяжёлые операции (Telegram MTProto, веб-парсинг) не блокируют API
  - Независимый цикл жизни: перезапуск API не прерывает текущий сбор
  - Независимое масштабирование worker-ов
  - Чистый graceful shutdown по SIGTERM/SIGINT

Переменные окружения:
  Те же что и у API (DB_*, ML_API_URL, TELEGRAM_*, PIPELINE_INTERVAL_MINUTES).
  Задаются через docker-compose.yml.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import types

import httpx

from services.collector.base import reset_http_client, set_http_client
from services.ml_client import MLClient
from services.scheduler import scheduler_loop

# Логирование настраивается через basicConfig — достаточно для worker-процесса,
# который не имеет HTTP-сервера с Uvicorn/Gunicorn логгерами.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)

# Подавляем детальные логи httpx — каждый успешный запрос не нужен в продакшн-логах.
# Оставляем WARNING, чтобы видеть только сетевые проблемы.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


async def _run_worker() -> None:
    """Инициализирует зависимости и запускает бесконечный цикл scheduler-а.

    Использует async with для HTTP-клиента, чтобы гарантировать закрытие
    всех соединений при любом завершении (штатном или аварийном).

    Регистрирует обработчик SIGTERM через asyncio, потому что worker запускается
    как PID 1 в Docker-контейнере. Ядро Linux не доставляет сигналы с действием
    SIG_DFL процессу PID 1, поэтому без явного обработчика SIGTERM был бы проигнорирован.
    docker stop → SIGTERM → CancelledError → finally-ветка очищает ресурсы.
    """
    logger.info("Collector worker: инициализация")

    loop = asyncio.get_running_loop()
    # asyncio.run() оборачивает корутину в Task — захватываем ссылку до регистрации
    # обработчика. В самом обработчике asyncio.current_task() вернёт None (вызов
    # из callback, не из задачи), поэтому используем замыкание над worker_task.
    worker_task = asyncio.current_task()

    def _handle_sigterm() -> None:
        """Преобразует SIGTERM в отмену корутины _run_worker через ссылку из замыкания."""
        logger.info("Collector worker: получен SIGTERM, инициируем graceful shutdown")
        if worker_task is not None:
            worker_task.cancel()

    # SIGTERM нужен для docker stop; SIGINT уже обрабатывается asyncio.run()
    loop.add_signal_handler(signal.SIGTERM, _handle_sigterm)

    async with httpx.AsyncClient() as http_client:
        set_http_client(http_client)
        logger.info("HTTP-клиент инициализирован")

        ml_client = MLClient()
        logger.info("ML-клиент инициализирован")

        # scheduler_loop ожидает объект с атрибутом app.state.ml_client —
        # используем SimpleNamespace вместо реального FastAPI-приложения.
        app_state = types.SimpleNamespace()
        app_state.ml_client = ml_client

        fake_app = types.SimpleNamespace()
        fake_app.state = app_state

        try:
            # scheduler_loop — бесконечный цикл; завершается только по CancelledError
            await scheduler_loop(fake_app)
        finally:
            logger.info("Collector worker: завершение, закрываем ML-клиент")
            await ml_client.close()
            reset_http_client()
            logger.info("Collector worker: HTTP-клиент закрыт")


def main() -> None:
    """Синхронная точка входа. Запускает asyncio event loop с корректной обработкой сигналов."""
    logger.info("Collector worker: запуск")

    try:
        asyncio.run(_run_worker())
    except KeyboardInterrupt:
        # Штатное завершение по Ctrl+C или SIGINT — не является ошибкой
        logger.info("Collector worker: получен сигнал завершения (KeyboardInterrupt), выходим")
    except asyncio.CancelledError:
        # asyncio.run() перехватывает CancelledError из _run_worker() при SIGTERM.
        # Ресурсы уже очищены в finally-блоке _run_worker() — здесь только логируем.
        logger.info("Collector worker: завершён по SIGTERM (CancelledError)")
    except Exception:
        logger.exception("Collector worker: аварийное завершение")
        raise

    logger.info("Collector worker: остановлен")


if __name__ == "__main__":
    main()
