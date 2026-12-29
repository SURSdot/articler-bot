"""Фоновая задача keep-alive: пассивно пингует /_proxy/health на Render, чтобы он не засыпал."""

import asyncio
import logging

import aiohttp

from config import DEFAULT_STORAGE_USER_AGENT

logger = logging.getLogger(__name__)


async def run_keepalive_loop(
    *,
    url: str,
    interval_seconds: int,
    timeout_seconds: int,
) -> None:
    """Периодически отправляет лёгкий GET-запрос на Render-прокси до отмены задачи."""
    logger.info("Keep-alive для Render включён: %s (каждые %s с)", url, interval_seconds)
    timeout = aiohttp.ClientTimeout(total=float(timeout_seconds))
    headers = {"User-Agent": DEFAULT_STORAGE_USER_AGENT}

    async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
        # Первая пауза позволяет приложению полностью завершиться со стартом
        await asyncio.sleep(interval_seconds)
        while True:
            try:
                async with session.get(url) as response:
                    if response.status >= 400:
                        logger.warning("Keep-alive %s вернул HTTP %s", url, response.status)
                    else:
                        logger.debug("Keep-alive OK (%s): HTTP %s", url, response.status)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Keep-alive ошибка (%s): %s", url, exc)

            await asyncio.sleep(interval_seconds)