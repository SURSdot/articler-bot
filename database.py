"""Асинхронный репозиторий Supabase PostgreSQL: статьи, корзина, версии, публикации, расписание, медиа и эмодзи."""

import json
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import asyncpg

from config import MAX_REVISIONS_PER_ARTICLE, Settings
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
        deleted_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "ALTER TABLE public.articles ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ",
    """
    CREATE INDEX IF NOT EXISTS idx_articles_user_updated
        ON public.articles (user_id, updated_at DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_articles_user_active_updated
        ON public.articles (user_id, deleted_at, updated_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS public.article_publications (
        id TEXT PRIMARY KEY,
        article_id TEXT NOT NULL REFERENCES public.articles (id) ON DELETE CASCADE,
        user_id BIGINT NOT NULL,
        channel_id BIGINT NOT NULL,
        message_id BIGINT NOT NULL,
        channel_title TEXT NOT NULL DEFAULT '',
        channel_username TEXT NOT NULL DEFAULT '',
        delivery_mode TEXT NOT NULL DEFAULT 'direct',
        content_hash TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active',
        published_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        last_edited_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE (channel_id, message_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_publications_article
        ON public.article_publications (article_id, published_at DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_publications_user
        ON public.article_publications (user_id, published_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS public.scheduled_posts (
        id TEXT PRIMARY KEY,
        article_id TEXT NOT NULL REFERENCES public.articles (id) ON DELETE CASCADE,
        user_id BIGINT NOT NULL,
        channel_id BIGINT NOT NULL,
        channel_title TEXT NOT NULL DEFAULT '',
        scheduled_for TIMESTAMPTZ NOT NULL,
        disable_notification BOOLEAN NOT NULL DEFAULT FALSE,
        protect_content BOOLEAN NOT NULL DEFAULT FALSE,
        delivery_mode TEXT NOT NULL DEFAULT 'direct',
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        last_error TEXT,
        result_message_id BIGINT,
        locked_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_scheduled_due
        ON public.scheduled_posts (status, scheduled_for ASC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_scheduled_user
        ON public.scheduled_posts (user_id, scheduled_for ASC)
    """,
    """
    CREATE TABLE IF NOT EXISTS public.article_revisions (
        id TEXT PRIMARY KEY,
        article_id TEXT NOT NULL REFERENCES public.articles (id) ON DELETE CASCADE,
        user_id BIGINT NOT NULL,
        title TEXT NOT NULL,
        blocks JSONB NOT NULL DEFAULT '[]'::jsonb,
        settings JSONB NOT NULL DEFAULT '{}'::jsonb,
        reason TEXT NOT NULL DEFAULT 'manual',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_revisions_article_created
        ON public.article_revisions (article_id, created_at DESC)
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
    """
    INSERT INTO public.article_publications (
        id, article_id, user_id, channel_id, message_id, published_at, last_edited_at, status
    )
    SELECT
        md5(a.id || ':' || a.published_channel_id::text || ':' || a.published_message_id::text),
        a.id, a.user_id, a.published_channel_id, a.published_message_id,
        COALESCE(a.published_at, a.updated_at), COALESCE(a.published_at, a.updated_at), 'active'
    FROM public.articles a
    WHERE a.published_channel_id IS NOT NULL AND a.published_message_id IS NOT NULL
    ON CONFLICT (channel_id, message_id) DO NOTHING
    """,
    "ALTER TABLE public.articles ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.article_publications ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.scheduled_posts ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.article_revisions ENABLE ROW LEVEL SECURITY",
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


def _new_hex_id() -> str:
    return uuid.uuid4().hex


def _new_media_id() -> str:
    return f"m_{uuid.uuid4().hex[:20]}"


class Database:
    """Репозиторий Supabase PostgreSQL с транзакциями и без N+1."""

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
        keys = set(row.keys())
        return {
            "id": row["id"],
            "user_id": int(row["user_id"]),
            "title": row["title"],
            "blocks": _parse_jsonb(row["blocks"], []),
            "settings": _parse_jsonb(row["settings"], {}),
            "published_channel_id": int(row["published_channel_id"]) if row["published_channel_id"] is not None else None,
            "published_message_id": int(row["published_message_id"]) if row["published_message_id"] is not None else None,
            "published_at": _to_iso(row["published_at"]),
            "deleted_at": _to_iso(row["deleted_at"]) if "deleted_at" in keys else None,
            "created_at": _to_iso(row["created_at"]),
            "updated_at": _to_iso(row["updated_at"]),
            "publications_count": int(row["publications_count"]) if "publications_count" in keys else 0,
            "scheduled_count": int(row["scheduled_count"]) if "scheduled_count" in keys else 0,
            "has_unpublished_changes": bool(row["has_unpublished_changes"]) if "has_unpublished_changes" in keys else False,
        }

    @staticmethod
    def _row_to_publication(row: asyncpg.Record) -> dict[str, Any]:
        return {
            "id": row["id"],
            "article_id": row["article_id"],
            "user_id": int(row["user_id"]),
            "channel_id": int(row["channel_id"]),
            "message_id": int(row["message_id"]),
            "channel_title": row["channel_title"],
            "channel_username": row["channel_username"],
            "delivery_mode": row["delivery_mode"],
            "content_hash": row["content_hash"],
            "status": row["status"],
            "published_at": _to_iso(row["published_at"]),
            "last_edited_at": _to_iso(row["last_edited_at"]),
        }

    @staticmethod
    def _row_to_scheduled(row: asyncpg.Record) -> dict[str, Any]:
        keys = set(row.keys())
        return {
            "id": row["id"],
            "article_id": row["article_id"],
            "article_title": row["article_title"] if "article_title" in keys else "",
            "user_id": int(row["user_id"]),
            "channel_id": int(row["channel_id"]),
            "channel_title": row["channel_title"],
            "scheduled_for": _to_iso(row["scheduled_for"]),
            "disable_notification": bool(row["disable_notification"]),
            "protect_content": bool(row["protect_content"]),
            "delivery_mode": row["delivery_mode"],
            "status": row["status"],
            "attempts": int(row["attempts"]),
            "last_error": row["last_error"],
            "result_message_id": int(row["result_message_id"]) if row["result_message_id"] is not None else None,
            "created_at": _to_iso(row["created_at"]),
            "updated_at": _to_iso(row["updated_at"]),
        }

    @staticmethod
    def _row_to_revision(row: asyncpg.Record) -> dict[str, Any]:
        keys = set(row.keys())
        return {
            "id": row["id"],
            "article_id": row["article_id"],
            "title": row["title"],
            "blocks": _parse_jsonb(row["blocks"], []) if "blocks" in keys else [],
            "settings": _parse_jsonb(row["settings"], {}) if "settings" in keys else {},
            "blocks_count": int(row["blocks_count"]) if "blocks_count" in keys else 0,
            "reason": row["reason"],
            "created_at": _to_iso(row["created_at"]),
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

    # --- Статьи, поиск, фильтры, корзина ---

    async def list_articles(
        self,
        user_id: int,
        *,
        limit: int,
        offset: int,
        status_filter: str = "all",
        search: str = "",
    ) -> tuple[list[dict[str, Any]], int]:
        where_parts = ["a.user_id = $1"]
        params: list[Any] = [user_id]

        if status_filter == "trash":
            where_parts.append("a.deleted_at IS NOT NULL")
        else:
            where_parts.append("a.deleted_at IS NULL")
            if status_filter == "draft":
                where_parts.append(
                    "NOT EXISTS (SELECT 1 FROM public.article_publications p WHERE p.article_id = a.id AND p.status = 'active')"
                )
            elif status_filter == "published":
                where_parts.append(
                    "EXISTS (SELECT 1 FROM public.article_publications p WHERE p.article_id = a.id AND p.status = 'active')"
                )
            elif status_filter == "scheduled":
                where_parts.append(
                    "EXISTS (SELECT 1 FROM public.scheduled_posts s WHERE s.article_id = a.id AND s.status IN ('pending', 'sending'))"
                )

        cleaned_search = search.strip()
        if cleaned_search:
            params.append(f"%{cleaned_search}%")
            where_parts.append(f"a.title ILIKE ${len(params)}")

        where_sql = " AND ".join(where_parts)
        count_sql = f"SELECT COUNT(*) FROM public.articles a WHERE {where_sql}"

        limit_idx = len(params) + 1
        offset_idx = len(params) + 2
        list_sql = f"""
            SELECT
                a.*,
                COALESCE(pub.active_count, 0) AS publications_count,
                COALESCE(sch.pending_count, 0) AS scheduled_count,
                CASE
                    WHEN COALESCE(pub.active_count, 0) > 0 AND a.updated_at > pub.max_edited_at
                    THEN TRUE
                    ELSE FALSE
                END AS has_unpublished_changes
            FROM public.articles a
            LEFT JOIN (
                SELECT article_id,
                       COUNT(*) FILTER (WHERE status = 'active') AS active_count,
                       MAX(last_edited_at) FILTER (WHERE status = 'active') AS max_edited_at
                FROM public.article_publications
                GROUP BY article_id
            ) pub ON pub.article_id = a.id
            LEFT JOIN (
                SELECT article_id,
                       COUNT(*) FILTER (WHERE status IN ('pending', 'sending')) AS pending_count
                FROM public.scheduled_posts
                GROUP BY article_id
            ) sch ON sch.article_id = a.id
            WHERE {where_sql}
            ORDER BY COALESCE(a.deleted_at, a.updated_at) DESC
            LIMIT ${limit_idx} OFFSET ${offset_idx}
        """

        async with self.pool.acquire() as conn:
            total = int(await conn.fetchval(count_sql, *params) or 0)
            rows = await conn.fetch(list_sql, *params, limit, offset)
        return [self._row_to_article(row) for row in rows], total

    async def get_article(
        self,
        article_id: str,
        user_id: int,
        *,
        include_deleted: bool = False,
        include_relations: bool = False,
    ) -> dict[str, Any]:
        deleted_clause = "" if include_deleted else "AND a.deleted_at IS NULL"
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT
                    a.*,
                    COALESCE(pub.active_count, 0) AS publications_count,
                    COALESCE(sch.pending_count, 0) AS scheduled_count,
                    CASE
                        WHEN COALESCE(pub.active_count, 0) > 0 AND a.updated_at > pub.max_edited_at
                        THEN TRUE
                        ELSE FALSE
                    END AS has_unpublished_changes
                FROM public.articles a
                LEFT JOIN (
                    SELECT article_id,
                           COUNT(*) FILTER (WHERE status = 'active') AS active_count,
                           MAX(last_edited_at) FILTER (WHERE status = 'active') AS max_edited_at
                    FROM public.article_publications
                    GROUP BY article_id
                ) pub ON pub.article_id = a.id
                LEFT JOIN (
                    SELECT article_id,
                           COUNT(*) FILTER (WHERE status IN ('pending', 'sending')) AS pending_count
                    FROM public.scheduled_posts
                    GROUP BY article_id
                ) sch ON sch.article_id = a.id
                WHERE a.id = $1 AND a.user_id = $2 {deleted_clause}
                """,
                article_id,
                user_id,
            )
            if row is None:
                raise NotFoundError("Статья не найдена")
            article = self._row_to_article(row)
            if include_relations:
                pub_rows = await conn.fetch(
                    """
                    SELECT * FROM public.article_publications
                    WHERE article_id = $1 AND user_id = $2
                    ORDER BY published_at DESC
                    """,
                    article_id,
                    user_id,
                )
                sch_rows = await conn.fetch(
                    """
                    SELECT s.*, a.title AS article_title
                    FROM public.scheduled_posts s
                    JOIN public.articles a ON a.id = s.article_id
                    WHERE s.article_id = $1 AND s.user_id = $2 AND s.status IN ('pending', 'sending', 'failed')
                    ORDER BY s.scheduled_for ASC
                    """,
                    article_id,
                    user_id,
                )
                article["publications"] = [self._row_to_publication(r) for r in pub_rows]
                article["scheduled_posts"] = [self._row_to_scheduled(r) for r in sch_rows]
        return article

    async def create_article(
        self,
        user_id: int,
        title: str,
        blocks: list[dict[str, Any]],
        settings: dict[str, Any],
    ) -> dict[str, Any]:
        article_id = _new_hex_id()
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
                WHERE id = $5 AND user_id = $6 AND deleted_at IS NULL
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
        return await self.get_article(article_id, user_id, include_relations=True)

    async def soft_delete_article(self, article_id: str, user_id: int) -> None:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                deleted_id = await conn.fetchval(
                    """
                    UPDATE public.articles
                    SET deleted_at = $1, updated_at = $1
                    WHERE id = $2 AND user_id = $3 AND deleted_at IS NULL
                    RETURNING id
                    """,
                    now,
                    article_id,
                    user_id,
                )
                if deleted_id is None:
                    raise NotFoundError("Статья не найдена")
                # Отменяем отложенные публикации статьи, перемещённой в корзину
                await conn.execute(
                    """
                    UPDATE public.scheduled_posts
                    SET status = 'cancelled', updated_at = $1
                    WHERE article_id = $2 AND user_id = $3 AND status = 'pending'
                    """,
                    now,
                    article_id,
                    user_id,
                )

    async def restore_article(self, article_id: str, user_id: int) -> dict[str, Any]:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            restored_id = await conn.fetchval(
                """
                UPDATE public.articles
                SET deleted_at = NULL, updated_at = $1
                WHERE id = $2 AND user_id = $3 AND deleted_at IS NOT NULL
                RETURNING id
                """,
                now,
                article_id,
                user_id,
            )
        if restored_id is None:
            raise NotFoundError("Статья не найдена в корзине")
        return await self.get_article(article_id, user_id, include_relations=True)

    async def delete_article_permanent(self, article_id: str, user_id: int) -> None:
        async with self.pool.acquire() as conn:
            deleted_id = await conn.fetchval(
                "DELETE FROM public.articles WHERE id = $1 AND user_id = $2 RETURNING id",
                article_id,
                user_id,
            )
        if deleted_id is None:
            raise NotFoundError("Статья не найдена")

    async def purge_expired_trash(self, retention_days: int) -> int:
        async with self.pool.acquire() as conn:
            result = await conn.execute(
                """
                DELETE FROM public.articles
                WHERE deleted_at IS NOT NULL
                  AND deleted_at < NOW() - make_interval(days => $1::int)
                """,
                retention_days,
            )
        # asyncpg возвращает строку вида "DELETE N"
        try:
            return int(result.split()[-1])
        except (ValueError, IndexError):
            return 0

    async def duplicate_article(self, article_id: str, user_id: int) -> dict[str, Any]:
        source = await self.get_article(article_id, user_id)
        return await self.create_article(
            user_id=user_id,
            title=f"{source['title']} (копия)",
            blocks=source["blocks"],
            settings=source["settings"],
        )

    # --- Мульти-публикации ---

    async def record_publication(
        self,
        *,
        article_id: str,
        user_id: int,
        channel_id: int,
        message_id: int,
        channel_title: str,
        channel_username: str,
        delivery_mode: str,
        content_hash: str,
    ) -> dict[str, Any]:
        pub_id = _new_hex_id()
        now = _utc_now()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    INSERT INTO public.article_publications (
                        id, article_id, user_id, channel_id, message_id,
                        channel_title, channel_username, delivery_mode, content_hash,
                        status, published_at, last_edited_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'active', $10, $10)
                    RETURNING *
                    """,
                    pub_id,
                    article_id,
                    user_id,
                    channel_id,
                    message_id,
                    channel_title,
                    channel_username,
                    delivery_mode,
                    content_hash,
                    now,
                )
                # Поддерживаем старые сводные поля на articles для обратной совместимости
                await conn.execute(
                    """
                    UPDATE public.articles
                    SET published_channel_id = $1,
                        published_message_id = $2,
                        published_at = $3
                    WHERE id = $4 AND user_id = $5
                    """,
                    channel_id,
                    message_id,
                    now,
                    article_id,
                    user_id,
                )
        return self._row_to_publication(row)

    async def list_publications(self, article_id: str, user_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT * FROM public.article_publications
                WHERE article_id = $1 AND user_id = $2
                ORDER BY published_at DESC
                """,
                article_id,
                user_id,
            )
        return [self._row_to_publication(r) for r in rows]

    async def get_publication(self, publication_id: str, user_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM public.article_publications WHERE id = $1 AND user_id = $2",
                publication_id,
                user_id,
            )
        if row is None:
            raise NotFoundError("Публикация не найдена")
        return self._row_to_publication(row)

    async def mark_publication_edited(self, publication_id: str, user_id: int, content_hash: str) -> dict[str, Any]:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE public.article_publications
                SET last_edited_at = $1, content_hash = $2, status = 'active'
                WHERE id = $3 AND user_id = $4
                RETURNING *
                """,
                now,
                content_hash,
                publication_id,
                user_id,
            )
        if row is None:
            raise NotFoundError("Публикация не найдена")
        return self._row_to_publication(row)

    async def mark_publication_status(self, publication_id: str, user_id: int, status: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                "UPDATE public.article_publications SET status = $1 WHERE id = $2 AND user_id = $3",
                status,
                publication_id,
                user_id,
            )

    async def delete_publication(self, publication_id: str, user_id: int) -> None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    DELETE FROM public.article_publications
                    WHERE id = $1 AND user_id = $2
                    RETURNING article_id
                    """,
                    publication_id,
                    user_id,
                )
                if row is None:
                    raise NotFoundError("Публикация не найдена")
                latest = await conn.fetchrow(
                    """
                    SELECT channel_id, message_id, published_at
                    FROM public.article_publications
                    WHERE article_id = $1 AND user_id = $2 AND status = 'active'
                    ORDER BY published_at DESC
                    LIMIT 1
                    """,
                    row["article_id"],
                    user_id,
                )
                if latest is None:
                    await conn.execute(
                        """
                        UPDATE public.articles
                        SET published_channel_id = NULL, published_message_id = NULL, published_at = NULL
                        WHERE id = $1 AND user_id = $2
                        """,
                        row["article_id"],
                        user_id,
                    )
                else:
                    await conn.execute(
                        """
                        UPDATE public.articles
                        SET published_channel_id = $1, published_message_id = $2, published_at = $3
                        WHERE id = $4 AND user_id = $5
                        """,
                        latest["channel_id"],
                        latest["message_id"],
                        latest["published_at"],
                        row["article_id"],
                        user_id,
                    )

    # --- Отложенный постинг ---

    async def create_scheduled_post(
        self,
        *,
        article_id: str,
        user_id: int,
        channel_id: int,
        channel_title: str,
        scheduled_for: datetime,
        disable_notification: bool,
        protect_content: bool,
        delivery_mode: str,
    ) -> dict[str, Any]:
        sid = _new_hex_id()
        now = _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO public.scheduled_posts (
                    id, article_id, user_id, channel_id, channel_title, scheduled_for,
                    disable_notification, protect_content, delivery_mode, status,
                    attempts, created_at, updated_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'pending', 0, $10, $10)
                RETURNING *
                """,
                sid,
                article_id,
                user_id,
                channel_id,
                channel_title,
                scheduled_for,
                disable_notification,
                protect_content,
                delivery_mode,
                now,
            )
        return self._row_to_scheduled(row)

    async def list_scheduled_posts(
        self,
        user_id: int,
        *,
        article_id: str | None = None,
    ) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            if article_id:
                rows = await conn.fetch(
                    """
                    SELECT s.*, a.title AS article_title
                    FROM public.scheduled_posts s
                    JOIN public.articles a ON a.id = s.article_id
                    WHERE s.user_id = $1 AND s.article_id = $2
                      AND s.status IN ('pending', 'sending', 'failed')
                    ORDER BY s.scheduled_for ASC
                    """,
                    user_id,
                    article_id,
                )
            else:
                rows = await conn.fetch(
                    """
                    SELECT s.*, a.title AS article_title
                    FROM public.scheduled_posts s
                    JOIN public.articles a ON a.id = s.article_id
                    WHERE s.user_id = $1 AND s.status IN ('pending', 'sending', 'failed')
                    ORDER BY s.scheduled_for ASC
                    """,
                    user_id,
                )
        return [self._row_to_scheduled(r) for r in rows]

    async def cancel_scheduled_post(self, schedule_id: str, user_id: int) -> None:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            deleted_id = await conn.fetchval(
                """
                UPDATE public.scheduled_posts
                SET status = 'cancelled', updated_at = $1
                WHERE id = $2 AND user_id = $3 AND status IN ('pending', 'failed')
                RETURNING id
                """,
                now,
                schedule_id,
                user_id,
            )
        if deleted_id is None:
            raise NotFoundError("Отложенная публикация не найдена или уже выполняется")

    async def recover_stale_scheduled_locks(self, lock_timeout_seconds: int) -> int:
        async with self.pool.acquire() as conn:
            result = await conn.execute(
                """
                UPDATE public.scheduled_posts
                SET status = 'pending', locked_at = NULL, updated_at = NOW()
                WHERE status = 'sending'
                  AND locked_at IS NOT NULL
                  AND locked_at < NOW() - make_interval(secs => $1::int)
                """,
                lock_timeout_seconds,
            )
        try:
            return int(result.split()[-1])
        except (ValueError, IndexError):
            return 0

    async def claim_due_scheduled_posts(self, batch_size: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                UPDATE public.scheduled_posts
                SET status = 'sending',
                    locked_at = NOW(),
                    attempts = attempts + 1,
                    updated_at = NOW()
                WHERE id IN (
                    SELECT s.id
                    FROM public.scheduled_posts s
                    JOIN public.articles a ON a.id = s.article_id
                    WHERE s.status = 'pending'
                      AND s.scheduled_for <= NOW()
                      AND a.deleted_at IS NULL
                    ORDER BY s.scheduled_for ASC
                    LIMIT $1
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING *
                """,
                batch_size,
            )
        return [self._row_to_scheduled(r) for r in rows]

    async def mark_scheduled_sent(self, schedule_id: str, message_id: int) -> None:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE public.scheduled_posts
                SET status = 'sent',
                    result_message_id = $1,
                    last_error = NULL,
                    locked_at = NULL,
                    updated_at = $2
                WHERE id = $3
                """,
                message_id,
                now,
                schedule_id,
            )

    async def mark_scheduled_retry_or_failed(
        self,
        schedule_id: str,
        *,
        error_message: str,
        final_fail: bool,
    ) -> None:
        now = _utc_now()
        next_status = "failed" if final_fail else "pending"
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE public.scheduled_posts
                SET status = $1,
                    last_error = $2,
                    locked_at = NULL,
                    updated_at = $3
                WHERE id = $4
                """,
                next_status,
                error_message[:500],
                now,
                schedule_id,
            )

    # --- История версий ---

    async def create_revision(
        self,
        *,
        article_id: str,
        user_id: int,
        title: str,
        blocks: list[dict[str, Any]],
        settings: dict[str, Any],
        reason: str = "manual",
    ) -> dict[str, Any]:
        rev_id = _new_hex_id()
        now = _utc_now()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    INSERT INTO public.article_revisions (
                        id, article_id, user_id, title, blocks, settings, reason, created_at
                    )
                    VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7, $8)
                    RETURNING id, article_id, title, reason, created_at,
                              jsonb_array_length(blocks) AS blocks_count
                    """,
                    rev_id,
                    article_id,
                    user_id,
                    title,
                    json.dumps(blocks, ensure_ascii=False),
                    json.dumps(settings, ensure_ascii=False),
                    reason,
                    now,
                )
                await conn.execute(
                    """
                    DELETE FROM public.article_revisions
                    WHERE article_id = $1 AND id NOT IN (
                        SELECT id FROM public.article_revisions
                        WHERE article_id = $1
                        ORDER BY created_at DESC, id DESC
                        LIMIT $2
                    )
                    """,
                    article_id,
                    MAX_REVISIONS_PER_ARTICLE,
                )
        return self._row_to_revision(row)

    async def list_revisions(self, article_id: str, user_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id, article_id, title, reason, created_at,
                       jsonb_array_length(blocks) AS blocks_count
                FROM public.article_revisions
                WHERE article_id = $1 AND user_id = $2
                ORDER BY created_at DESC, id DESC
                """,
                article_id,
                user_id,
            )
        return [self._row_to_revision(r) for r in rows]

    async def get_revision(self, revision_id: str, article_id: str, user_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT *, jsonb_array_length(blocks) AS blocks_count
                FROM public.article_revisions
                WHERE id = $1 AND article_id = $2 AND user_id = $3
                """,
                revision_id,
                article_id,
                user_id,
            )
        if row is None:
            raise NotFoundError("Версия статьи не найдена")
        return self._row_to_revision(row)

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