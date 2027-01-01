"""Точка входа: FastAPI + Supabase + Bot + Scheduler + Keep-alive + Render relay."""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Final

import aiohttp
import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo
from fastapi import FastAPI

from api import create_api_app
from bot_handlers import create_bot_router
from config import DEFAULT_STORAGE_USER_AGENT, HEADER_PROXY_SECRET, Settings, get_settings
from database import Database
from emoji_service import EmojiService
from keepalive import run_keepalive_loop
from scheduler import run_scheduler_loop
from storage import create_media_storage
from telegram_publisher import TelegramPublisher

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

DEFAULT_RELAY_POOL_LIMIT: Final[int] = 100


class RelayAiohttpSession(AiohttpSession):
    """Aiohttp-сессия с заголовком X-Proxy-Secret для исходящего relay через Render."""

    def __init__(
        self,
        *,
        extra_headers: dict[str, str],
        limit: int = DEFAULT_RELAY_POOL_LIMIT,
        timeout: float = 60.0,
        **kwargs: Any,
    ) -> None:
        super().__init__(limit=limit, timeout=timeout, **kwargs)
        self._extra_headers = {
            "User-Agent": DEFAULT_STORAGE_USER_AGENT,
            **extra_headers,
        }
        self._connector_limit = limit
        self._request_timeout = timeout

    async def create_session(self) -> aiohttp.ClientSession:
        if self._should_reset_connector:
            await self.close()
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=self._connector_limit),
                headers=self._extra_headers,
                timeout=aiohttp.ClientTimeout(total=self._request_timeout),
            )
            self._should_reset_connector = False
        return self._session


def _create_bot_session(settings: Settings) -> AiohttpSession | None:
    if not settings.telegram_api_base:
        return None
    api_server = TelegramAPIServer.from_base(settings.telegram_api_base)
    headers = (
        {HEADER_PROXY_SECRET: settings.proxy_shared_secret}
        if settings.proxy_shared_secret
        else {}
    )
    logger.info("Исходящие запросы Bot API идут через relay: %s", settings.telegram_api_base)
    return RelayAiohttpSession(
        api=api_server,
        limit=DEFAULT_RELAY_POOL_LIMIT,
        timeout=float(settings.request_timeout_seconds),
        extra_headers=headers,
    )


async def _configure_bot_ui(bot: Bot, webapp_url: str) -> None:
    """Регистрирует все команды бота (включая /faq и /bookmarks) и кнопку запуска Mini App."""
    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Открыть редактор статей"),
            BotCommand(command="new", description="Создать новую статью"),
            BotCommand(command="bookmarks", description="Мои сохранённые статьи"),
            BotCommand(command="channels", description="Мои подключённые каналы"),
            BotCommand(command="connect", description="Подключить канал по @username"),
            BotCommand(command="addemoji", description="Добавить пак кастомных эмодзи"),
            BotCommand(command="emojis", description="Мои паки эмодзи"),
            BotCommand(command="delemoji", description="Удалить пак эмодзи"),
            BotCommand(command="faq", description="Частые вопросы и инструкции"),
            BotCommand(command="help", description="Краткая справка"),
        ]
    )
    await bot.set_chat_menu_button(
        menu_button=MenuButtonWebApp(
            text="Редактор",
            web_app=WebAppInfo(url=webapp_url),
        )
    )


def build_application() -> FastAPI:
    """Собирает все зависимости и возвращает FastAPI-приложение."""
    settings = get_settings()

    db = Database(settings)
    storage = create_media_storage(settings)
    session = _create_bot_session(settings)
    bot = Bot(
        token=settings.bot_token,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()
    publisher = TelegramPublisher(bot=bot, db=db, storage=storage, settings=settings)
    emoji_service = EmojiService(bot=bot, db=db, storage=storage, settings=settings)
    dp.include_router(
        create_bot_router(
            settings=settings,
            db=db,
            publisher=publisher,
            emoji_service=emoji_service,
        )
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await db.connect()
        await storage.startup()
        background_tasks: list[asyncio.Task[None]] = []
        try:
            await _configure_bot_ui(bot, settings.webapp_url)
            if settings.bot_mode == "webhook":
                if not settings.webhook_secret:
                    raise RuntimeError("В режиме BOT_MODE=webhook требуется WEBHOOK_SECRET")
                webhook_url = f"{settings.webapp_url}{settings.webhook_path}"
                await bot.set_webhook(
                    url=webhook_url,
                    secret_token=settings.webhook_secret,
                    drop_pending_updates=True,
                )
                logger.info("Webhook установлен через прокси: %s", webhook_url)
            else:
                await bot.delete_webhook(drop_pending_updates=True)
                background_tasks.append(
                    asyncio.create_task(
                        dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
                    )
                )
                logger.info("Бот запущен в режиме long-polling")

            if settings.scheduler_enabled:
                background_tasks.append(asyncio.create_task(run_scheduler_loop(db, publisher)))

            if settings.render_keepalive_interval_seconds > 0:
                background_tasks.append(
                    asyncio.create_task(
                        run_keepalive_loop(
                            url=settings.resolved_keepalive_url,
                            interval_seconds=settings.render_keepalive_interval_seconds,
                            timeout_seconds=settings.render_keepalive_timeout_seconds,
                        )
                    )
                )
            yield
        finally:
            for task in background_tasks:
                task.cancel()
            for task in background_tasks:
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            await bot.session.close()
            await storage.shutdown()
            await db.close()
            logger.info("Сервис корректно остановлен")

    return create_api_app(
        settings=settings,
        db=db,
        storage=storage,
        bot=bot,
        dp=dp,
        publisher=publisher,
        emoji_service=emoji_service,
        lifespan=lifespan,
    )


app = build_application()

if __name__ == "__main__":
    cfg = get_settings()
    uvicorn.run(
        app,
        host=cfg.app_host,
        port=cfg.app_port,
        reload=False,
        proxy_headers=cfg.trust_proxy_headers,
        forwarded_allow_ips="*",
        timeout_keep_alive=cfg.request_timeout_seconds,
    )