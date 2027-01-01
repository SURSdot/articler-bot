"""Фоновый планировщик: отложенный постинг (FOR UPDATE SKIP LOCKED) и очистка просроченной корзины."""

import asyncio
import logging
import time

from config import (
    SCHEDULER_BATCH_SIZE,
    SCHEDULER_LOCK_TIMEOUT_SECONDS,
    SCHEDULER_MAX_ATTEMPTS,
    SCHEDULER_POLL_INTERVAL_SECONDS,
    TRASH_PURGE_INTERVAL_SECONDS,
    TRASH_RETENTION_DAYS,
)
from database import Database
from exceptions import AppError
from telegram_publisher import TelegramPublisher

logger = logging.getLogger(__name__)


async def _process_single_job(
    job: dict,
    db: Database,
    publisher: TelegramPublisher,
) -> None:
    schedule_id = job["id"]
    user_id = int(job["user_id"])
    channel_id = int(job["channel_id"])
    attempts = int(job["attempts"])

    try:
        article = await db.get_article(job["article_id"], user_id)
        result = await publisher.publish_to_channel(
            user_id=user_id,
            article=article,
            channel_id=channel_id,
            disable_notification=bool(job["disable_notification"]),
            protect_content=bool(job["protect_content"]),
            delivery_mode=str(job.get("delivery_mode") or "direct"),
            save_revision=True,
        )
        message_id = int(result["message_id"])
        await db.mark_scheduled_sent(schedule_id, message_id)
        ch_label = job.get("channel_title") or str(channel_id)
        await publisher.notify_user(
            user_id,
            f"Отложенная статья <b>{article['title']}</b> опубликована в канале <b>{ch_label}</b> (#{message_id}).",
        )
    except AppError as exc:
        final_fail = attempts >= SCHEDULER_MAX_ATTEMPTS
        await db.mark_scheduled_retry_or_failed(
            schedule_id,
            error_message=exc.message,
            final_fail=final_fail,
        )
        if final_fail:
            await publisher.notify_user(
                user_id,
                f"Не удалось опубликовать отложенный пост (канал {job.get('channel_title') or channel_id}):\n{exc.message}",
            )
    except Exception as exc:
        logger.exception("Неожиданная ошибка планировщика для задачи %s: %s", schedule_id, exc)
        final_fail = attempts >= SCHEDULER_MAX_ATTEMPTS
        await db.mark_scheduled_retry_or_failed(
            schedule_id,
            error_message=str(exc),
            final_fail=final_fail,
        )
        if final_fail:
            await publisher.notify_user(
                user_id,
                f"Отложенная публикация завершилась ошибкой: {exc}",
            )


async def run_scheduler_loop(db: Database, publisher: TelegramPublisher) -> None:
    """Основной цикл фонового планировщика."""
    recovered = await db.recover_stale_scheduled_locks(SCHEDULER_LOCK_TIMEOUT_SECONDS)
    if recovered:
        logger.info("Восстановлено зависших задач планировщика: %s", recovered)

    last_purge_at = 0.0
    logger.info("Планировщик отложенных публикаций запущен (интервал %s с)", SCHEDULER_POLL_INTERVAL_SECONDS)

    while True:
        try:
            due_jobs = await db.claim_due_scheduled_posts(SCHEDULER_BATCH_SIZE)
            for job in due_jobs:
                await _process_single_job(job, db, publisher)

            now_mono = time.monotonic()
            if (now_mono - last_purge_at) >= TRASH_PURGE_INTERVAL_SECONDS:
                purged = await db.purge_expired_trash(TRASH_RETENTION_DAYS)
                if purged:
                    logger.info("Автоочистка корзины: удалено статей — %s", purged)
                last_purge_at = now_mono
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Ошибка итерации планировщика: %s", exc)

        await asyncio.sleep(SCHEDULER_POLL_INTERVAL_SECONDS)