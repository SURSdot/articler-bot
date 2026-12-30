"""Асинхронный репозиторий Supabase PostgreSQL на базе пула asyncpg."""

import json
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import asyncpg

from config import Settings
from exceptions import NotFoundError

SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS public.articles (
        id TEXT PRIMARY KEY,
        user_id BIGINT NOT NULL,
        title TEXT NOT NULL,
        blocks JSONB NOT NULL DEFAULT '[]'::jsonb,
        settings JSONB NOT NULL DEFAULT '{}'::jsonb,
        published_channel_id BIGINT,
        published_message_id BIGINT,
        published_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_articles_user_updated
        ON public.articles (user_id, updated_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS public.channels (
        user_id BIGINT NOT NULL,
        chat_id BIGINT NOT NULL,
        title TEXT NOT NULL,
        username TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (user_id, chat_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS public.media_assets (
        id TEXT PRIMARY KEY,
        user_id BIGINT NOT NULL,
        media_kind TEXT NOT NULL,
        title TEXT NOT NULL,
        mime_type TEXT NOT NULL,
        telegram_file_id TEXT,
        storage_key TEXT,
        file_size BIGINT NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_media_user_created
        ON public.media_assets (user_id, created_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS public.custom_emoji_packs (
        user_id BIGINT NOT NULL,
        short_name TEXT NOT NULL,
        title TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (user_id, short_name)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_emoji_packs_user_created
        ON public.custom_emoji_packs (user_id, created_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS public.custom_emoji_items (
        pack_short_name TEXT NOT NULL,
        custom_emoji_id TEXT NOT NULL,
        emoji TEXT NOT NULL DEFAULT '🙂',
        position INTEGER NOT NULL DEFAULT 0,
        thumbnail_file_id TEXT,
        sticker_file_id TEXT,
        is_animated BOOLEAN NOT NULL DEFAULT FALSE,
        is_video BOOLEAN NOT NULL DEFAULT FALSE,
        needs_repainting BOOLEAN NOT NULL DEFAULT FALSE,
        thumb_storage_key TEXT,
        thumb_mime_type TEXT,
        PRIMARY KEY (pack_short_name, custom_emoji_id)
    )
    """,
    """
    ALTER TABLE public.custom_emoji_items
        ADD COLUMN IF NOT EXISTS needs_repainting BOOLEAN NOT NULL DEFAULT FALSE
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_emoji_items_pack_pos
        ON public.custom_emoji_items (pack_short_name, position ASC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_emoji_items_custom_id
        ON public.custom_emoji_items (custom_emoji_id)
    """,
    "ALTER TABLE public.articles ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.channels ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.media_assets ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.custom_emoji_packs ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.custom_emoji_items ENABLE ROW LEVEL SECURITY",
)

LOCAL_DB_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _to_iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parse_jsonb(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, str):
        return json.loads(value)
    return value


def _new_article_id() -> str:
    return uuid.uuid4().hex


def _new_media_id() -> str:
    return f"m_{uuid.uuid4().hex[:20]}"


class Database:
    """Репозиторий статей, каналов, медиатеки и кастомных эмодзи-паков в Supabase."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        parsed = urlparse(self._settings.supabase_db_url)
        host = (parsed.hostname or "").lower()
        ssl_mode: str | bool = False if host in LOCAL_DB_HOSTS else "require"

        self._pool = await asyncpg.create_pool(
            dsn=self._settings.supabase_db_url,
            min_size=self._settings.supabase_db_pool_min,
            max_size=self._settings.supabase_db_pool_max,
            statement_cache_size=self._settings.supabase_db_statement_cache_size,
            command_timeout=float(self._settings.request_timeout_seconds),
            ssl=ssl_mode,
        )

        if self._settings.supabase_auto_init_schema:
            async with self.pool.acquire() as conn:
                for statement in SCHEMA_STATEMENTS:
                    await conn.execute(statement)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    @property
    def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("Пул подключений к Supabase не инициализирован")
        return self._pool

    @staticmethod
    def _row_to_article(row: asyncpg.Record) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": int(row["user_id"]),
            "title": row["title"],
            "blocks": _parse_jsonb(row["blocks"], []),
            "settings": _parse_jsonb(row["settings"], {}),
            "published_channel_id": int(row["published_channel_id"]) if row["published_channel_id"] is not None else None,
            "published_message_id": int(row["published_message_id"]) if row["published_message_id"] is not None else None,
            "published_at": _to_iso(row["published_at"]),
            "created_at": _to_iso(row["created_at"]),
            "updated_at": _to_iso(row["updated_at"]),
        }

    @staticmethod
    def _row_to_media(row: asyncpg.Record) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": int(row["user_id"]),
            "media_kind": row["media_kind"],
            "title": row["title"],
            "mime_type": row["mime_type"],
            "telegram_file_id": row["telegram_file_id"],
            "storage_key": row["storage_key"],
            "file_size": int(row["file_size"]),
            "created_at": _to_iso(row["created_at"]),
        }

    # --- Статьи ---

    async def list_articles(self, user_id: int, *, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
        async with self.pool.acquire() as conn:
            total = int(
                await conn.fetchval(
                    "SELECT COUNT(*) FROM public.articles WHERE user_id = $1",
                    user_id,
                )
                or 0
            )
            rows = await conn.fetch(
                """
                SELECT * FROM public.articles
                WHERE user_id = $1
                ORDER BY updated_at DESC
                LIMIT $2 OFFSET $3
                """,
                user_id,
                limit,
                offset,
            )
        return [self._row_to_article(row) for row in rows], total

    async def get_article(self, article_id: str, user_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM public.articles WHERE id = $1 AND user_id = $2",
                article_id,
                user_id,
            )
        if row is None:
            raise NotFoundError("Статья не найдена")
        return self._row_to_article(row)

    async def create_article(
        self,
        user_id: int,
        title: str,
        blocks: list[dict[str, Any]],
        settings: dict[str, Any],
    ) -> dict[str, Any]:
        article_id = _new_article_id()
        now = _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO public.articles (id, user_id, title, blocks, settings, created_at, updated_at)
                VALUES ($1, $2, $3, $4::jsonb, $5::jsonb, $6, $7)
                RETURNING *
                """,
                article_id,
                user_id,
                title,
                json.dumps(blocks, ensure_ascii=False),
                json.dumps(settings, ensure_ascii=False),
                now,
                now,
            )
        return self._row_to_article(row)

    async def update_article(
        self,
        article_id: str,
        user_id: int,
        title: str,
        blocks: list[dict[str, Any]],
        settings: dict[str, Any],
    ) -> dict[str, Any]:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE public.articles
                SET title = $1, blocks = $2::jsonb, settings = $3::jsonb, updated_at = $4
                WHERE id = $5 AND user_id = $6
                RETURNING *
                """,
                title,
                json.dumps(blocks, ensure_ascii=False),
                json.dumps(settings, ensure_ascii=False),
                now,
                article_id,
                user_id,
            )
        if row is None:
            raise NotFoundError("Статья не найдена")
        return self._row_to_article(row)

    async def delete_article(self, article_id: str, user_id: int) -> None:
        async with self.pool.acquire() as conn:
            deleted_id = await conn.fetchval(
                "DELETE FROM public.articles WHERE id = $1 AND user_id = $2 RETURNING id",
                article_id,
                user_id,
            )
        if deleted_id is None:
            raise NotFoundError("Статья не найдена")

    async def duplicate_article(self, article_id: str, user_id: int) -> dict[str, Any]:
        source = await self.get_article(article_id, user_id)
        return await self.create_article(
            user_id=user_id,
            title=f"{source['title']} (копия)",
            blocks=source["blocks"],
            settings=source["settings"],
        )

    async def mark_article_published(
        self,
        article_id: str,
        user_id: int,
        channel_id: int,
        message_id: int,
    ) -> dict[str, Any]:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE public.articles
                SET published_channel_id = $1,
                    published_message_id = $2,
                    published_at = $3,
                    updated_at = $3
                WHERE id = $4 AND user_id = $5
                RETURNING *
                """,
                channel_id,
                message_id,
                now,
                article_id,
                user_id,
            )
        if row is None:
            raise NotFoundError("Статья не найдена")
        return self._row_to_article(row)

    # --- Каналы ---

    async def list_channels(self, user_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM public.channels WHERE user_id = $1 ORDER BY created_at DESC",
                user_id,
            )
        return [
            {
                "chat_id": int(row["chat_id"]),
                "title": row["title"],
                "username": row["username"],
                "created_at": _to_iso(row["created_at"]),
            }
            for row in rows
        ]

    async def upsert_channel(self, user_id: int, chat_id: int, title: str, username: str) -> dict[str, Any]:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO public.channels (user_id, chat_id, title, username, created_at)
                VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (user_id, chat_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    username = EXCLUDED.username
                RETURNING *
                """,
                user_id,
                chat_id,
                title,
                username,
                now,
            )
        return {
            "chat_id": int(row["chat_id"]),
            "title": row["title"],
            "username": row["username"],
            "created_at": _to_iso(row["created_at"]),
        }

    async def delete_channel(self, user_id: int, chat_id: int) -> None:
        async with self.pool.acquire() as conn:
            deleted = await conn.fetchval(
                "DELETE FROM public.channels WHERE user_id = $1 AND chat_id = $2 RETURNING chat_id",
                user_id,
                chat_id,
            )
        if deleted is None:
            raise NotFoundError("Канал не найден")

    # --- Медиатека ---

    async def list_media(self, user_id: int, *, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
        async with self.pool.acquire() as conn:
            total = int(
                await conn.fetchval(
                    "SELECT COUNT(*) FROM public.media_assets WHERE user_id = $1",
                    user_id,
                )
                or 0
            )
            rows = await conn.fetch(
                """
                SELECT * FROM public.media_assets
                WHERE user_id = $1
                ORDER BY created_at DESC
                LIMIT $2 OFFSET $3
                """,
                user_id,
                limit,
                offset,
            )
        return [self._row_to_media(row) for row in rows], total

    async def get_media(self, media_id: str, user_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM public.media_assets WHERE id = $1 AND user_id = $2",
                media_id,
                user_id,
            )
        if row is None:
            raise NotFoundError("Медиафайл не найден")
        return self._row_to_media(row)

    async def get_media_by_ids(self, media_ids: list[str], user_id: int) -> dict[str, dict[str, Any]]:
        if not media_ids:
            return {}
        unique_ids = list(dict.fromkeys(media_ids))
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM public.media_assets WHERE user_id = $1 AND id = ANY($2::text[])",
                user_id,
                unique_ids,
            )
        return {row["id"]: self._row_to_media(row) for row in rows}

    async def create_media(
        self,
        *,
        user_id: int,
        media_kind: str,
        title: str,
        mime_type: str,
        telegram_file_id: str | None = None,
        local_filename: str | None = None,
        storage_key: str | None = None,
        file_size: int = 0,
    ) -> dict[str, Any]:
        media_id = _new_media_id()
        now = _utc_now()
        resolved_key = storage_key or local_filename
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO public.media_assets
                    (id, user_id, media_kind, title, mime_type, telegram_file_id, storage_key, file_size, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                RETURNING *
                """,
                media_id,
                user_id,
                media_kind,
                title,
                mime_type,
                telegram_file_id,
                resolved_key,
                file_size,
                now,
            )
        return self._row_to_media(row)

    async def delete_media(self, media_id: str, user_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "DELETE FROM public.media_assets WHERE id = $1 AND user_id = $2 RETURNING *",
                media_id,
                user_id,
            )
        if row is None:
            raise NotFoundError("Медиафайл не найден")
        return self._row_to_media(row)

    async def update_media_file_id(self, media_id: str, user_id: int, telegram_file_id: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                "UPDATE public.media_assets SET telegram_file_id = $1 WHERE id = $2 AND user_id = $3",
                telegram_file_id,
                media_id,
                user_id,
            )

    # --- Кастомные эмодзи-паки ---

    async def upsert_emoji_pack(
        self,
        *,
        user_id: int,
        short_name: str,
        title: str,
        items: list[dict[str, Any]],
    ) -> None:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO public.custom_emoji_packs (user_id, short_name, title, created_at)
                    VALUES ($1, $2, $3, $4)
                    ON CONFLICT (user_id, short_name) DO UPDATE SET
                        title = EXCLUDED.title
                    """,
                    user_id,
                    short_name,
                    title,
                    now,
                )
                rows_to_insert = [
                    (
                        short_name,
                        item["custom_emoji_id"],
                        item["emoji"],
                        item["position"],
                        item["thumbnail_file_id"],
                        item["sticker_file_id"],
                        item["is_animated"],
                        item["is_video"],
                        bool(item.get("needs_repainting", False)),
                    )
                    for item in items
                ]
                await conn.executemany(
                    """
                    INSERT INTO public.custom_emoji_items (
                        pack_short_name, custom_emoji_id, emoji, position,
                        thumbnail_file_id, sticker_file_id, is_animated, is_video, needs_repainting
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                    ON CONFLICT (pack_short_name, custom_emoji_id) DO UPDATE SET
                        emoji = EXCLUDED.emoji,
                        position = EXCLUDED.position,
                        thumbnail_file_id = EXCLUDED.thumbnail_file_id,
                        sticker_file_id = EXCLUDED.sticker_file_id,
                        is_animated = EXCLUDED.is_animated,
                        is_video = EXCLUDED.is_video,
                        needs_repainting = EXCLUDED.needs_repainting
                    """,
                    rows_to_insert,
                )
                current_ids = [item["custom_emoji_id"] for item in items]
                await conn.execute(
                    """
                    DELETE FROM public.custom_emoji_items
                    WHERE pack_short_name = $1 AND NOT (custom_emoji_id = ANY($2::text[]))
                    """,
                    short_name,
                    current_ids,
                )

    async def list_emoji_packs_meta(self, user_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT short_name, title, created_at
                FROM public.custom_emoji_packs
                WHERE user_id = $1
                ORDER BY created_at DESC
                """,
                user_id,
            )
        return [
            {
                "short_name": row["short_name"],
                "title": row["title"],
                "created_at": _to_iso(row["created_at"]),
            }
            for row in rows
        ]

    async def list_emoji_packs_with_items(self, user_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            pack_rows = await conn.fetch(
                """
                SELECT short_name, title, created_at
                FROM public.custom_emoji_packs
                WHERE user_id = $1
                ORDER BY created_at DESC
                """,
                user_id,
            )
            if not pack_rows:
                return []
            pack_names = [row["short_name"] for row in pack_rows]
            item_rows = await conn.fetch(
                """
                SELECT pack_short_name, custom_emoji_id, emoji, position,
                       thumbnail_file_id, is_animated, is_video, needs_repainting
                FROM public.custom_emoji_items
                WHERE pack_short_name = ANY($1::text[])
                ORDER BY position ASC
                """,
                pack_names,
            )

        items_by_pack: dict[str, list[dict[str, Any]]] = {name: [] for name in pack_names}
        for row in item_rows:
            has_static_preview = bool(row["thumbnail_file_id"]) or (not row["is_animated"] and not row["is_video"])
            items_by_pack[row["pack_short_name"]].append(
                {
                    "custom_emoji_id": row["custom_emoji_id"],
                    "emoji": row["emoji"],
                    "is_animated": bool(row["is_animated"]),
                    "is_video": bool(row["is_video"]),
                    "needs_repainting": bool(row["needs_repainting"]),
                    "has_preview": has_static_preview,
                }
            )

        return [
            {
                "short_name": row["short_name"],
                "title": row["title"],
                "created_at": _to_iso(row["created_at"]),
                "items": items_by_pack.get(row["short_name"], []),
            }
            for row in pack_rows
        ]

    async def delete_emoji_pack(self, user_id: int, short_name: str) -> list[str]:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                deleted_name = await conn.fetchval(
                    """
                    DELETE FROM public.custom_emoji_packs
                    WHERE user_id = $1 AND LOWER(short_name) = LOWER($2)
                    RETURNING short_name
                    """,
                    user_id,
                    short_name,
                )
                if deleted_name is None:
                    raise NotFoundError("Пак эмодзи не найден")

                remaining_refs = int(
                    await conn.fetchval(
                        "SELECT COUNT(*) FROM public.custom_emoji_packs WHERE short_name = $1",
                        deleted_name,
                    )
                    or 0
                )
                if remaining_refs > 0:
                    return []

                removed_rows = await conn.fetch(
                    """
                    DELETE FROM public.custom_emoji_items
                    WHERE pack_short_name = $1
                    RETURNING thumb_storage_key
                    """,
                    deleted_name,
                )
                return [str(r["thumb_storage_key"]) for r in removed_rows if r["thumb_storage_key"]]

    async def get_emoji_item_by_id(self, custom_emoji_id: str) -> dict[str, Any] | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT custom_emoji_id, emoji, thumbnail_file_id, sticker_file_id,
                       is_animated, is_video, needs_repainting, thumb_storage_key, thumb_mime_type
                FROM public.custom_emoji_items
                WHERE custom_emoji_id = $1
                LIMIT 1
                """,
                custom_emoji_id,
            )
        if row is None:
            return None
        return dict(row)

    async def update_emoji_thumb_cache(self, custom_emoji_id: str, storage_key: str, mime_type: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE public.custom_emoji_items
                SET thumb_storage_key = $1, thumb_mime_type = $2
                WHERE custom_emoji_id = $3
                """,
                storage_key,
                mime_type,
                custom_emoji_id,
            )