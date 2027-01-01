"""Асинхронный репозиторий Supabase PostgreSQL (Этап 3: закладки, клики, голосования + аналитика)."""

import json
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import asyncpg

from config import MAX_REVISIONS_PER_ARTICLE, MAX_SNIPPETS_PER_USER, Settings
from exceptions import NotFoundError, ValidationError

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
    "CREATE INDEX IF NOT EXISTS idx_articles_user_updated ON public.articles (user_id, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_articles_user_active_updated ON public.articles (user_id, deleted_at, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_articles_blocks_gin ON public.articles USING GIN (blocks jsonb_path_ops)",
    """
    CREATE TABLE IF NOT EXISTS public.user_settings (
        user_id BIGINT PRIMARY KEY,
        timezone TEXT NOT NULL DEFAULT 'UTC',
        variables JSONB NOT NULL DEFAULT '{}'::jsonb,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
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
    "CREATE INDEX IF NOT EXISTS idx_publications_article ON public.article_publications (article_id, published_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_publications_user ON public.article_publications (user_id, published_at DESC)",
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
    "CREATE INDEX IF NOT EXISTS idx_scheduled_due ON public.scheduled_posts (status, scheduled_for ASC)",
    "CREATE INDEX IF NOT EXISTS idx_scheduled_user ON public.scheduled_posts (user_id, scheduled_for ASC)",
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
    "CREATE INDEX IF NOT EXISTS idx_revisions_article_created ON public.article_revisions (article_id, created_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS public.snippets (
        id TEXT PRIMARY KEY,
        user_id BIGINT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'snippet',
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        blocks JSONB NOT NULL DEFAULT '[]'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT snippets_kind_check CHECK (kind IN ('template', 'snippet'))
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_snippets_user_kind_updated ON public.snippets (user_id, kind, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_snippets_blocks_gin ON public.snippets USING GIN (blocks jsonb_path_ops)",
    """
    CREATE TABLE IF NOT EXISTS public.article_button_events (
        id TEXT PRIMARY KEY,
        article_id TEXT NOT NULL REFERENCES public.articles (id) ON DELETE CASCADE,
        widget_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        option_index INTEGER,
        voter_user_id BIGINT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_btn_events_article_widget ON public.article_button_events (article_id, widget_id)",
    """
    CREATE TABLE IF NOT EXISTS public.article_quiz_votes (
        article_id TEXT NOT NULL REFERENCES public.articles (id) ON DELETE CASCADE,
        widget_id TEXT NOT NULL,
        voter_user_id BIGINT NOT NULL,
        option_index INTEGER NOT NULL,
        voted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (article_id, widget_id, voter_user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS public.article_bookmarks (
        user_id BIGINT NOT NULL,
        article_id TEXT NOT NULL REFERENCES public.articles (id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (user_id, article_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_bookmarks_user_created ON public.article_bookmarks (user_id, created_at DESC)",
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
    "CREATE INDEX IF NOT EXISTS idx_media_user_created ON public.media_assets (user_id, created_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS public.custom_emoji_packs (
        user_id BIGINT NOT NULL,
        short_name TEXT NOT NULL,
        title TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (user_id, short_name)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_emoji_packs_user_created ON public.custom_emoji_packs (user_id, created_at DESC)",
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
    "ALTER TABLE public.custom_emoji_items ADD COLUMN IF NOT EXISTS needs_repainting BOOLEAN NOT NULL DEFAULT FALSE",
    "CREATE INDEX IF NOT EXISTS idx_emoji_items_pack_pos ON public.custom_emoji_items (pack_short_name, position ASC)",
    "CREATE INDEX IF NOT EXISTS idx_emoji_items_custom_id ON public.custom_emoji_items (custom_emoji_id)",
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
    "ALTER TABLE public.user_settings ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.article_publications ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.scheduled_posts ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.article_revisions ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.snippets ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.article_button_events ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.article_quiz_votes ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.article_bookmarks ENABLE ROW LEVEL SECURITY",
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
    return json.loads(value) if isinstance(value, str) else value


def _new_hex_id() -> str:
    return uuid.uuid4().hex


def _new_media_id() -> str:
    return f"m_{uuid.uuid4().hex[:20]}"


def _replace_snippet_in_block_list(
    current_blocks: list[dict[str, Any]], snippet_id: str, tagged_replacement: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], bool]:
    next_blocks: list[dict[str, Any]] = []
    inserted_group = False
    changed = False
    for blk in current_blocks:
        if isinstance(blk, dict) and blk.get("snippet_id") == snippet_id:
            changed = True
            if not inserted_group:
                next_blocks.extend(tagged_replacement)
                inserted_group = True
        else:
            inserted_group = False
            next_blocks.append(blk)
    return next_blocks, changed


class Database:
    """Репозиторий Supabase PostgreSQL."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        host = (urlparse(self._settings.supabase_db_url).hostname or "").lower()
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
                for stmt in SCHEMA_STATEMENTS:
                    await conn.execute(stmt)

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
            "id": row["id"], "user_id": int(row["user_id"]), "title": row["title"],
            "blocks": _parse_jsonb(row["blocks"], []), "settings": _parse_jsonb(row["settings"], {}),
            "published_channel_id": int(row["published_channel_id"]) if row["published_channel_id"] is not None else None,
            "published_message_id": int(row["published_message_id"]) if row["published_message_id"] is not None else None,
            "published_at": _to_iso(row["published_at"]),
            "deleted_at": _to_iso(row["deleted_at"]) if "deleted_at" in keys else None,
            "created_at": _to_iso(row["created_at"]), "updated_at": _to_iso(row["updated_at"]),
            "publications_count": int(row["publications_count"]) if "publications_count" in keys else 0,
            "scheduled_count": int(row["scheduled_count"]) if "scheduled_count" in keys else 0,
            "has_unpublished_changes": bool(row["has_unpublished_changes"]) if "has_unpublished_changes" in keys else False,
        }

    @staticmethod
    def _row_to_publication(row: asyncpg.Record) -> dict[str, Any]:
        return {
            "id": row["id"], "article_id": row["article_id"], "user_id": int(row["user_id"]),
            "channel_id": int(row["channel_id"]), "message_id": int(row["message_id"]),
            "channel_title": row["channel_title"], "channel_username": row["channel_username"],
            "delivery_mode": row["delivery_mode"], "content_hash": row["content_hash"],
            "status": row["status"], "published_at": _to_iso(row["published_at"]),
            "last_edited_at": _to_iso(row["last_edited_at"]),
        }

    @staticmethod
    def _row_to_scheduled(row: asyncpg.Record) -> dict[str, Any]:
        keys = set(row.keys())
        return {
            "id": row["id"], "article_id": row["article_id"],
            "article_title": row["article_title"] if "article_title" in keys else "",
            "user_id": int(row["user_id"]), "channel_id": int(row["channel_id"]),
            "channel_title": row["channel_title"], "scheduled_for": _to_iso(row["scheduled_for"]),
            "disable_notification": bool(row["disable_notification"]),
            "protect_content": bool(row["protect_content"]),
            "delivery_mode": row["delivery_mode"], "status": row["status"],
            "attempts": int(row["attempts"]), "last_error": row["last_error"],
            "result_message_id": int(row["result_message_id"]) if row["result_message_id"] is not None else None,
            "created_at": _to_iso(row["created_at"]), "updated_at": _to_iso(row["updated_at"]),
        }

    @staticmethod
    def _row_to_revision(row: asyncpg.Record) -> dict[str, Any]:
        keys = set(row.keys())
        return {
            "id": row["id"], "article_id": row["article_id"], "title": row["title"],
            "blocks": _parse_jsonb(row["blocks"], []) if "blocks" in keys else [],
            "settings": _parse_jsonb(row["settings"], {}) if "settings" in keys else {},
            "blocks_count": int(row["blocks_count"]) if "blocks_count" in keys else 0,
            "reason": row["reason"], "created_at": _to_iso(row["created_at"]),
        }

    @staticmethod
    def _row_to_snippet(row: asyncpg.Record) -> dict[str, Any]:
        blocks = _parse_jsonb(row["blocks"], [])
        return {
            "id": row["id"], "user_id": int(row["user_id"]), "kind": row["kind"],
            "title": row["title"], "description": row["description"], "blocks": blocks,
            "blocks_count": len(blocks), "created_at": _to_iso(row["created_at"]),
            "updated_at": _to_iso(row["updated_at"]),
        }

    @staticmethod
    def _row_to_media(row: asyncpg.Record) -> dict[str, Any]:
        return {
            "id": row["id"], "user_id": int(row["user_id"]), "media_kind": row["media_kind"],
            "title": row["title"], "mime_type": row["mime_type"],
            "telegram_file_id": row["telegram_file_id"], "storage_key": row["storage_key"],
            "file_size": int(row["file_size"]), "created_at": _to_iso(row["created_at"]),
        }

    # --- Настройки профиля ---

    async def get_user_settings(self, user_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT timezone, variables, updated_at FROM public.user_settings WHERE user_id=$1", user_id)
        if row is None:
            return {"timezone": "UTC", "variables": {}, "updated_at": None}
        raw_vars = _parse_jsonb(row["variables"], {})
        return {
            "timezone": row["timezone"] or "UTC",
            "variables": {str(k): str(v) for k, v in raw_vars.items()} if isinstance(raw_vars, dict) else {},
            "updated_at": _to_iso(row["updated_at"]),
        }

    async def upsert_user_settings(self, user_id: int, timezone_name: str, variables: dict[str, str]) -> dict[str, Any]:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "INSERT INTO public.user_settings (user_id, timezone, variables, updated_at) VALUES ($1,$2,$3::jsonb,$4) ON CONFLICT (user_id) DO UPDATE SET timezone=EXCLUDED.timezone, variables=EXCLUDED.variables, updated_at=EXCLUDED.updated_at RETURNING timezone, variables, updated_at",
                user_id, timezone_name, json.dumps(variables, ensure_ascii=False), now,
            )
        raw_vars = _parse_jsonb(row["variables"], {})
        return {
            "timezone": row["timezone"],
            "variables": {str(k): str(v) for k, v in raw_vars.items()} if isinstance(raw_vars, dict) else {},
            "updated_at": _to_iso(row["updated_at"]),
        }

    # --- Статьи ---

    async def list_articles(self, user_id: int, *, limit: int, offset: int, status_filter: str = "all", search: str = "") -> tuple[list[dict[str, Any]], int]:
        where_parts = ["a.user_id = $1"]
        params: list[Any] = [user_id]
        if status_filter == "trash":
            where_parts.append("a.deleted_at IS NOT NULL")
        else:
            where_parts.append("a.deleted_at IS NULL")
            if status_filter == "draft":
                where_parts.append("NOT EXISTS (SELECT 1 FROM public.article_publications p WHERE p.article_id = a.id AND p.status = 'active')")
            elif status_filter == "published":
                where_parts.append("EXISTS (SELECT 1 FROM public.article_publications p WHERE p.article_id = a.id AND p.status = 'active')")
            elif status_filter == "scheduled":
                where_parts.append("EXISTS (SELECT 1 FROM public.scheduled_posts s WHERE s.article_id = a.id AND s.status IN ('pending', 'sending'))")
        cleaned = search.strip()
        if cleaned:
            params.append(f"%{cleaned}%")
            where_parts.append(f"a.title ILIKE ${len(params)}")
        where_sql = " AND ".join(where_parts)
        li, oi = len(params) + 1, len(params) + 2
        async with self.pool.acquire() as conn:
            total = int(await conn.fetchval(f"SELECT COUNT(*) FROM public.articles a WHERE {where_sql}", *params) or 0)
            rows = await conn.fetch(
                f"""
                SELECT a.*, COALESCE(pub.active_count, 0) AS publications_count,
                       COALESCE(sch.pending_count, 0) AS scheduled_count,
                       (COALESCE(pub.active_count, 0) > 0 AND a.updated_at > pub.max_edited_at) AS has_unpublished_changes
                FROM public.articles a
                LEFT JOIN (SELECT article_id, COUNT(*) FILTER (WHERE status = 'active') AS active_count, MAX(last_edited_at) FILTER (WHERE status = 'active') AS max_edited_at FROM public.article_publications GROUP BY article_id) pub ON pub.article_id = a.id
                LEFT JOIN (SELECT article_id, COUNT(*) FILTER (WHERE status IN ('pending', 'sending')) AS pending_count FROM public.scheduled_posts GROUP BY article_id) sch ON sch.article_id = a.id
                WHERE {where_sql}
                ORDER BY COALESCE(a.deleted_at, a.updated_at) DESC
                LIMIT ${li} OFFSET ${oi}
                """,
                *params, limit, offset,
            )
        return [self._row_to_article(r) for r in rows], total

    async def get_article(self, article_id: str, user_id: int, *, include_deleted: bool = False, include_relations: bool = False) -> dict[str, Any]:
        clause = "" if include_deleted else "AND a.deleted_at IS NULL"
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT a.*, COALESCE(pub.active_count, 0) AS publications_count,
                       COALESCE(sch.pending_count, 0) AS scheduled_count,
                       (COALESCE(pub.active_count, 0) > 0 AND a.updated_at > pub.max_edited_at) AS has_unpublished_changes
                FROM public.articles a
                LEFT JOIN (SELECT article_id, COUNT(*) FILTER (WHERE status = 'active') AS active_count, MAX(last_edited_at) FILTER (WHERE status = 'active') AS max_edited_at FROM public.article_publications GROUP BY article_id) pub ON pub.article_id = a.id
                LEFT JOIN (SELECT article_id, COUNT(*) FILTER (WHERE status IN ('pending', 'sending')) AS pending_count FROM public.scheduled_posts GROUP BY article_id) sch ON sch.article_id = a.id
                WHERE a.id = $1 AND a.user_id = $2 {clause}
                """,
                article_id, user_id,
            )
            if row is None:
                raise NotFoundError("Статья не найдена")
            article = self._row_to_article(row)
            if include_relations:
                pub_rows = await conn.fetch("SELECT * FROM public.article_publications WHERE article_id=$1 AND user_id=$2 ORDER BY published_at DESC", article_id, user_id)
                sch_rows = await conn.fetch("SELECT s.*, a.title AS article_title FROM public.scheduled_posts s JOIN public.articles a ON a.id=s.article_id WHERE s.article_id=$1 AND s.user_id=$2 AND s.status IN ('pending','sending','failed') ORDER BY s.scheduled_for ASC", article_id, user_id)
                article["publications"] = [self._row_to_publication(r) for r in pub_rows]
                article["scheduled_posts"] = [self._row_to_scheduled(r) for r in sch_rows]
        return article

    async def get_public_article(self, article_id: str) -> dict[str, Any] | None:
        """Возвращает статью и флаг наличия активных публикаций для обработки callback-кнопок читателей."""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT a.*,
                       EXISTS (SELECT 1 FROM public.article_publications p WHERE p.article_id = a.id AND p.status = 'active') AS is_published
                FROM public.articles a
                WHERE a.id = $1 AND a.deleted_at IS NULL
                """,
                article_id,
            )
        if row is None:
            return None
        article = self._row_to_article(row)
        article["is_published"] = bool(row["is_published"])
        return article

    async def create_article(self, user_id: int, title: str, blocks: list[dict[str, Any]], settings: dict[str, Any]) -> dict[str, Any]:
        aid, now = _new_hex_id(), _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("INSERT INTO public.articles (id, user_id, title, blocks, settings, created_at, updated_at) VALUES ($1,$2,$3,$4::jsonb,$5::jsonb,$6,$7) RETURNING *", aid, user_id, title, json.dumps(blocks, ensure_ascii=False), json.dumps(settings, ensure_ascii=False), now, now)
        return self._row_to_article(row)

    async def update_article(self, article_id: str, user_id: int, title: str, blocks: list[dict[str, Any]], settings: dict[str, Any]) -> dict[str, Any]:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("UPDATE public.articles SET title=$1, blocks=$2::jsonb, settings=$3::jsonb, updated_at=$4 WHERE id=$5 AND user_id=$6 AND deleted_at IS NULL RETURNING id", title, json.dumps(blocks, ensure_ascii=False), json.dumps(settings, ensure_ascii=False), now, article_id, user_id)
        if row is None:
            raise NotFoundError("Статья не найдена")
        return await self.get_article(article_id, user_id, include_relations=True)

    async def soft_delete_article(self, article_id: str, user_id: int) -> None:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                did = await conn.fetchval("UPDATE public.articles SET deleted_at=$1, updated_at=$1 WHERE id=$2 AND user_id=$3 AND deleted_at IS NULL RETURNING id", now, article_id, user_id)
                if did is None:
                    raise NotFoundError("Статья не найдена")
                await conn.execute("UPDATE public.scheduled_posts SET status='cancelled', updated_at=$1 WHERE article_id=$2 AND user_id=$3 AND status='pending'", now, article_id, user_id)

    async def restore_article(self, article_id: str, user_id: int) -> dict[str, Any]:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            rid = await conn.fetchval("UPDATE public.articles SET deleted_at=NULL, updated_at=$1 WHERE id=$2 AND user_id=$3 AND deleted_at IS NOT NULL RETURNING id", now, article_id, user_id)
        if rid is None:
            raise NotFoundError("Статья не найдена в корзине")
        return await self.get_article(article_id, user_id, include_relations=True)

    async def delete_article_permanent(self, article_id: str, user_id: int) -> None:
        async with self.pool.acquire() as conn:
            did = await conn.fetchval("DELETE FROM public.articles WHERE id=$1 AND user_id=$2 RETURNING id", article_id, user_id)
        if did is None:
            raise NotFoundError("Статья не найдена")

    async def purge_expired_trash(self, retention_days: int) -> int:
        async with self.pool.acquire() as conn:
            res = await conn.execute("DELETE FROM public.articles WHERE deleted_at IS NOT NULL AND deleted_at < NOW() - make_interval(days => $1::int)", retention_days)
        try:
            return int(res.split()[-1])
        except (ValueError, IndexError):
            return 0

    async def duplicate_article(self, article_id: str, user_id: int) -> dict[str, Any]:
        src = await self.get_article(article_id, user_id)
        return await self.create_article(user_id, f"{src['title']} (копия)", src["blocks"], src["settings"])

    # --- Публикации и календарь ---

    async def record_publication(self, *, article_id: str, user_id: int, channel_id: int, message_id: int, channel_title: str, channel_username: str, delivery_mode: str, content_hash: str) -> dict[str, Any]:
        pid, now = _new_hex_id(), _utc_now()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("INSERT INTO public.article_publications (id, article_id, user_id, channel_id, message_id, channel_title, channel_username, delivery_mode, content_hash, status, published_at, last_edited_at) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,'active',$10,$10) RETURNING *", pid, article_id, user_id, channel_id, message_id, channel_title, channel_username, delivery_mode, content_hash, now)
                await conn.execute("UPDATE public.articles SET published_channel_id=$1, published_message_id=$2, published_at=$3 WHERE id=$4 AND user_id=$5", channel_id, message_id, now, article_id, user_id)
        return self._row_to_publication(row)

    async def get_publication(self, publication_id: str, user_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM public.article_publications WHERE id=$1 AND user_id=$2", publication_id, user_id)
        if row is None:
            raise NotFoundError("Публикация не найдена")
        return self._row_to_publication(row)

    async def mark_publication_edited(self, publication_id: str, user_id: int, content_hash: str) -> dict[str, Any]:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("UPDATE public.article_publications SET last_edited_at=$1, content_hash=$2, status='active' WHERE id=$3 AND user_id=$4 RETURNING *", now, content_hash, publication_id, user_id)
        if row is None:
            raise NotFoundError("Публикация не найдена")
        return self._row_to_publication(row)

    async def mark_publication_status(self, publication_id: str, user_id: int, status: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE public.article_publications SET status=$1 WHERE id=$2 AND user_id=$3", status, publication_id, user_id)

    async def delete_publication(self, publication_id: str, user_id: int) -> None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("DELETE FROM public.article_publications WHERE id=$1 AND user_id=$2 RETURNING article_id", publication_id, user_id)
                if row is None:
                    raise NotFoundError("Публикация не найдена")
                latest = await conn.fetchrow("SELECT channel_id, message_id, published_at FROM public.article_publications WHERE article_id=$1 AND user_id=$2 AND status='active' ORDER BY published_at DESC LIMIT 1", row["article_id"], user_id)
                if latest is None:
                    await conn.execute("UPDATE public.articles SET published_channel_id=NULL, published_message_id=NULL, published_at=NULL WHERE id=$1 AND user_id=$2", row["article_id"], user_id)
                else:
                    await conn.execute("UPDATE public.articles SET published_channel_id=$1, published_message_id=$2, published_at=$3 WHERE id=$4 AND user_id=$5", latest["channel_id"], latest["message_id"], latest["published_at"], row["article_id"], user_id)

    async def list_calendar_items(self, user_id: int, start_utc: datetime, end_utc: datetime) -> dict[str, list[dict[str, Any]]]:
        async with self.pool.acquire() as conn:
            sch_rows = await conn.fetch("SELECT s.*, a.title AS article_title FROM public.scheduled_posts s JOIN public.articles a ON a.id=s.article_id WHERE s.user_id=$1 AND a.deleted_at IS NULL AND s.status IN ('pending','sending','failed') AND s.scheduled_for>=$2 AND s.scheduled_for<=$3 ORDER BY s.scheduled_for ASC", user_id, start_utc, end_utc)
            pub_rows = await conn.fetch("SELECT p.*, a.title AS article_title FROM public.article_publications p JOIN public.articles a ON a.id=p.article_id WHERE p.user_id=$1 AND a.deleted_at IS NULL AND p.status='active' AND p.published_at>=$2 AND p.published_at<=$3 ORDER BY p.published_at ASC", user_id, start_utc, end_utc)
        return {"scheduled": [self._row_to_scheduled(r) for r in sch_rows], "published": [{**self._row_to_publication(r), "article_title": r["article_title"]} for r in pub_rows]}

    # --- Интерактивные виджеты, закладки и аналитика (Этап 3) ---

    async def record_button_event(self, *, article_id: str, widget_id: str, kind: str, voter_user_id: int, option_index: int | None = None) -> int:
        async with self.pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO public.article_button_events (id, article_id, widget_id, kind, option_index, voter_user_id, created_at) VALUES ($1,$2,$3,$4,$5,$6,$7)",
                _new_hex_id(), article_id, widget_id, kind, option_index, voter_user_id, _utc_now(),
            )
            total = await conn.fetchval(
                "SELECT COUNT(*) FROM public.article_button_events WHERE article_id=$1 AND widget_id=$2 AND kind=$3",
                article_id, widget_id, kind,
            )
        return int(total or 0)

    async def record_quiz_vote(self, *, article_id: str, widget_id: str, voter_user_id: int, option_index: int) -> dict[int, int]:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO public.article_quiz_votes (article_id, widget_id, voter_user_id, option_index, voted_at)
                    VALUES ($1, $2, $3, $4, $5)
                    ON CONFLICT (article_id, widget_id, voter_user_id) DO UPDATE SET
                        option_index = EXCLUDED.option_index,
                        voted_at = EXCLUDED.voted_at
                    """,
                    article_id, widget_id, voter_user_id, option_index, now,
                )
                await conn.execute(
                    "INSERT INTO public.article_button_events (id, article_id, widget_id, kind, option_index, voter_user_id, created_at) VALUES ($1,$2,$3,'quiz',$4,$5,$6)",
                    _new_hex_id(), article_id, widget_id, option_index, voter_user_id, now,
                )
                rows = await conn.fetch(
                    "SELECT option_index, COUNT(*) AS cnt FROM public.article_quiz_votes WHERE article_id=$1 AND widget_id=$2 GROUP BY option_index",
                    article_id, widget_id,
                )
        return {int(r["option_index"]): int(r["cnt"]) for r in rows}

    async def add_bookmark(self, user_id: int, article_id: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO public.article_bookmarks (user_id, article_id, created_at) VALUES ($1, $2, $3) ON CONFLICT (user_id, article_id) DO NOTHING",
                user_id, article_id, _utc_now(),
            )

    async def list_user_bookmarks(self, user_id: int, *, limit: int = 20) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT a.id, a.title, b.created_at AS bookmarked_at
                FROM public.article_bookmarks b
                JOIN public.articles a ON a.id = b.article_id
                WHERE b.user_id = $1 AND a.deleted_at IS NULL
                ORDER BY b.created_at DESC
                LIMIT $2
                """,
                user_id, limit,
            )
        return [{"article_id": r["id"], "title": r["title"], "bookmarked_at": _to_iso(r["bookmarked_at"])} for r in rows]

    async def get_article_analytics(self, article_id: str, user_id: int) -> dict[str, Any]:
        article = await self.get_article(article_id, user_id)
        async with self.pool.acquire() as conn:
            totals_row = await conn.fetchrow(
                "SELECT COUNT(*) AS total_clicks, COUNT(DISTINCT voter_user_id) AS unique_users FROM public.article_button_events WHERE article_id=$1",
                article_id,
            )
            bookmark_count = int(
                await conn.fetchval("SELECT COUNT(*) FROM public.article_bookmarks WHERE article_id=$1", article_id) or 0
            )
            widget_rows = await conn.fetch(
                "SELECT widget_id, kind, COUNT(*) AS clicks, COUNT(DISTINCT voter_user_id) AS unique_users FROM public.article_button_events WHERE article_id=$1 GROUP BY widget_id, kind",
                article_id,
            )
            quiz_rows = await conn.fetch(
                "SELECT widget_id, option_index, COUNT(*) AS votes FROM public.article_quiz_votes WHERE article_id=$1 GROUP BY widget_id, option_index ORDER BY option_index ASC",
                article_id,
            )

        stats_by_wid = {
            r["widget_id"]: {"clicks": int(r["clicks"]), "unique_users": int(r["unique_users"])}
            for r in widget_rows
        }
        quiz_by_wid: dict[str, dict[int, int]] = {}
        for qr in quiz_rows:
            quiz_by_wid.setdefault(qr["widget_id"], {})[int(qr["option_index"])] = int(qr["votes"])

        widgets_report: list[dict[str, Any]] = []
        for idx, block in enumerate(article.get("blocks", []), start=1):
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "widget":
                wid = str(block.get("widget_id") or "")
                wkind = str(block.get("widget_kind") or "cta")
                wstats = stats_by_wid.get(wid, {"clicks": 0, "unique_users": 0})
                entry: dict[str, Any] = {
                    "block_index": idx,
                    "widget_id": wid,
                    "kind": wkind,
                    "label": block.get("question") or block.get("label") or wkind,
                    "clicks": wstats["clicks"],
                    "unique_users": wstats["unique_users"],
                }
                if wkind == "quiz":
                    vote_map = quiz_by_wid.get(wid, {})
                    total_votes = sum(vote_map.values())
                    options_stats = []
                    for o_idx, opt in enumerate(block.get("options", [])):
                        cnt = vote_map.get(o_idx, 0)
                        pct = round((cnt / total_votes) * 100) if total_votes > 0 else 0
                        options_stats.append({
                            "text": str(opt.get("text") if isinstance(opt, dict) else opt),
                            "votes": cnt,
                            "percent": pct,
                        })
                    entry["total_votes"] = total_votes
                    entry["options"] = options_stats
                widgets_report.append(entry)
            elif btype == "buttons":
                wid = str(block.get("widget_id") or "")
                for b_idx, btn in enumerate(block.get("buttons", [])):
                    if isinstance(btn, dict) and btn.get("button_type") == "callback_data" and wid:
                        wstats = stats_by_wid.get(wid, {"clicks": 0, "unique_users": 0})
                        widgets_report.append({
                            "block_index": idx,
                            "widget_id": wid,
                            "kind": "callback",
                            "label": str(btn.get("text") or "Кнопка"),
                            "clicks": wstats["clicks"],
                            "unique_users": wstats["unique_users"],
                        })
                        break

        return {
            "article_id": article_id,
            "total_clicks": int(totals_row["total_clicks"]) if totals_row else 0,
            "unique_readers": int(totals_row["unique_users"]) if totals_row else 0,
            "bookmarks": bookmark_count,
            "widgets": widgets_report,
        }

    # --- Отложенный постинг ---

    async def create_scheduled_post(self, *, article_id: str, user_id: int, channel_id: int, channel_title: str, scheduled_for: datetime, disable_notification: bool, protect_content: bool, delivery_mode: str) -> dict[str, Any]:
        sid, now = _new_hex_id(), _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("INSERT INTO public.scheduled_posts (id, article_id, user_id, channel_id, channel_title, scheduled_for, disable_notification, protect_content, delivery_mode, status, attempts, created_at, updated_at) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,'pending',0,$10,$10) RETURNING *", sid, article_id, user_id, channel_id, channel_title, scheduled_for, disable_notification, protect_content, delivery_mode, now)
        return self._row_to_scheduled(row)

    async def list_scheduled_posts(self, user_id: int, *, article_id: str | None = None) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            if article_id:
                rows = await conn.fetch("SELECT s.*, a.title AS article_title FROM public.scheduled_posts s JOIN public.articles a ON a.id=s.article_id WHERE s.user_id=$1 AND s.article_id=$2 AND s.status IN ('pending','sending','failed') ORDER BY s.scheduled_for ASC", user_id, article_id)
            else:
                rows = await conn.fetch("SELECT s.*, a.title AS article_title FROM public.scheduled_posts s JOIN public.articles a ON a.id=s.article_id WHERE s.user_id=$1 AND s.status IN ('pending','sending','failed') ORDER BY s.scheduled_for ASC", user_id)
        return [self._row_to_scheduled(r) for r in rows]

    async def cancel_scheduled_post(self, schedule_id: str, user_id: int) -> None:
        async with self.pool.acquire() as conn:
            did = await conn.fetchval("UPDATE public.scheduled_posts SET status='cancelled', updated_at=$1 WHERE id=$2 AND user_id=$3 AND status IN ('pending','failed') RETURNING id", _utc_now(), schedule_id, user_id)
        if did is None:
            raise NotFoundError("Отложенная публикация не найдена или уже выполняется")

    async def recover_stale_scheduled_locks(self, lock_timeout_seconds: int) -> int:
        async with self.pool.acquire() as conn:
            res = await conn.execute("UPDATE public.scheduled_posts SET status='pending', locked_at=NULL, updated_at=NOW() WHERE status='sending' AND locked_at IS NOT NULL AND locked_at < NOW() - make_interval(secs => $1::int)", lock_timeout_seconds)
        try:
            return int(res.split()[-1])
        except (ValueError, IndexError):
            return 0

    async def claim_due_scheduled_posts(self, batch_size: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("UPDATE public.scheduled_posts SET status='sending', locked_at=NOW(), attempts=attempts+1, updated_at=NOW() WHERE id IN (SELECT s.id FROM public.scheduled_posts s JOIN public.articles a ON a.id=s.article_id WHERE s.status='pending' AND s.scheduled_for<=NOW() AND a.deleted_at IS NULL ORDER BY s.scheduled_for ASC LIMIT $1 FOR UPDATE SKIP LOCKED) RETURNING *", batch_size)
        return [self._row_to_scheduled(r) for r in rows]

    async def mark_scheduled_sent(self, schedule_id: str, message_id: int) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE public.scheduled_posts SET status='sent', result_message_id=$1, last_error=NULL, locked_at=NULL, updated_at=$2 WHERE id=$3", message_id, _utc_now(), schedule_id)

    async def mark_scheduled_retry_or_failed(self, schedule_id: str, *, error_message: str, final_fail: bool) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE public.scheduled_posts SET status=$1, last_error=$2, locked_at=NULL, updated_at=$3 WHERE id=$4", "failed" if final_fail else "pending", error_message[:500], _utc_now(), schedule_id)

    # --- Версии ---

    async def _insert_revision_tx(self, conn: asyncpg.Connection, *, article_id: str, user_id: int, title: str, blocks: list[dict[str, Any]], settings: dict[str, Any], reason: str, now: datetime) -> asyncpg.Record:
        row = await conn.fetchrow("INSERT INTO public.article_revisions (id, article_id, user_id, title, blocks, settings, reason, created_at) VALUES ($1,$2,$3,$4,$5::jsonb,$6::jsonb,$7,$8) RETURNING id, article_id, title, reason, created_at, jsonb_array_length(blocks) AS blocks_count", _new_hex_id(), article_id, user_id, title, json.dumps(blocks, ensure_ascii=False), json.dumps(settings, ensure_ascii=False), reason, now)
        await conn.execute("DELETE FROM public.article_revisions WHERE article_id=$1 AND id NOT IN (SELECT id FROM public.article_revisions WHERE article_id=$1 ORDER BY created_at DESC, id DESC LIMIT $2)", article_id, MAX_REVISIONS_PER_ARTICLE)
        return row

    async def create_revision(self, *, article_id: str, user_id: int, title: str, blocks: list[dict[str, Any]], settings: dict[str, Any], reason: str = "manual") -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await self._insert_revision_tx(conn, article_id=article_id, user_id=user_id, title=title, blocks=blocks, settings=settings, reason=reason, now=_utc_now())
        return self._row_to_revision(row)

    async def list_revisions(self, article_id: str, user_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT id, article_id, title, reason, created_at, jsonb_array_length(blocks) AS blocks_count FROM public.article_revisions WHERE article_id=$1 AND user_id=$2 ORDER BY created_at DESC, id DESC", article_id, user_id)
        return [self._row_to_revision(r) for r in rows]

    async def get_revision(self, revision_id: str, article_id: str, user_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT *, jsonb_array_length(blocks) AS blocks_count FROM public.article_revisions WHERE id=$1 AND article_id=$2 AND user_id=$3", revision_id, article_id, user_id)
        if row is None:
            raise NotFoundError("Версия статьи не найдена")
        return self._row_to_revision(row)

    # --- Шаблоны и сниппеты ---

    async def list_snippets(self, user_id: int, *, kind: str | None = None) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM public.snippets WHERE user_id=$1 AND kind=$2 ORDER BY updated_at DESC", user_id, kind) if kind else await conn.fetch("SELECT * FROM public.snippets WHERE user_id=$1 ORDER BY kind ASC, updated_at DESC", user_id)
        return [self._row_to_snippet(r) for r in rows]

    async def get_snippet(self, snippet_id: str, user_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM public.snippets WHERE id=$1 AND user_id=$2", snippet_id, user_id)
        if row is None:
            raise NotFoundError("Шаблон или сниппет не найден")
        return self._row_to_snippet(row)

    async def create_snippet(self, *, user_id: int, kind: str, title: str, description: str, blocks: list[dict[str, Any]]) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            if int(await conn.fetchval("SELECT COUNT(*) FROM public.snippets WHERE user_id=$1", user_id) or 0) >= MAX_SNIPPETS_PER_USER:
                raise ValidationError(f"Можно сохранить не более {MAX_SNIPPETS_PER_USER} шаблонов и сниппетов")
            sid, now = _new_hex_id(), _utc_now()
            stored = [{**b, "snippet_id": sid} for b in blocks] if kind == "snippet" else blocks
            row = await conn.fetchrow("INSERT INTO public.snippets (id, user_id, kind, title, description, blocks, created_at, updated_at) VALUES ($1,$2,$3,$4,$5,$6::jsonb,$7,$7) RETURNING *", sid, user_id, kind, title, description, json.dumps(stored, ensure_ascii=False), now)
        return self._row_to_snippet(row)

    async def update_snippet(self, *, snippet_id: str, user_id: int, title: str, description: str, blocks: list[dict[str, Any]]) -> dict[str, Any]:
        existing = await self.get_snippet(snippet_id, user_id)
        now = _utc_now()
        stored = [{**b, "snippet_id": snippet_id} for b in blocks] if existing["kind"] == "snippet" else blocks
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("UPDATE public.snippets SET title=$1, description=$2, blocks=$3::jsonb, updated_at=$4 WHERE id=$5 AND user_id=$6 RETURNING *", title, description, json.dumps(stored, ensure_ascii=False), now, snippet_id, user_id)
        return self._row_to_snippet(row)

    async def propagate_snippet_to_targets(self, *, snippet_id: str, user_id: int, new_blocks: list[dict[str, Any]]) -> dict[str, int]:
        search_json = json.dumps([{"snippet_id": snippet_id}])
        tagged_replacement = [{**b, "snippet_id": snippet_id} for b in new_blocks]
        now = _utc_now()
        updated_articles, updated_templates = 0, 0
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                for row in await conn.fetch("SELECT id, title, blocks, settings FROM public.articles WHERE user_id=$1 AND deleted_at IS NULL AND blocks @> $2::jsonb", user_id, search_json):
                    cur_b, cur_s = _parse_jsonb(row["blocks"], []), _parse_jsonb(row["settings"], {})
                    next_b, changed = _replace_snippet_in_block_list(cur_b, snippet_id, tagged_replacement)
                    if changed:
                        await self._insert_revision_tx(conn, article_id=row["id"], user_id=user_id, title=row["title"], blocks=cur_b, settings=cur_s, reason="before_snippet_propagate", now=now)
                        await conn.execute("UPDATE public.articles SET blocks=$1::jsonb, updated_at=$2 WHERE id=$3 AND user_id=$4", json.dumps(next_b, ensure_ascii=False), now, row["id"], user_id)
                        updated_articles += 1
                for trow in await conn.fetch("SELECT id, blocks FROM public.snippets WHERE user_id=$1 AND kind='template' AND blocks @> $2::jsonb", user_id, search_json):
                    next_tb, changed = _replace_snippet_in_block_list(_parse_jsonb(trow["blocks"], []), snippet_id, tagged_replacement)
                    if changed:
                        await conn.execute("UPDATE public.snippets SET blocks=$1::jsonb, updated_at=$2 WHERE id=$3 AND user_id=$4", json.dumps(next_tb, ensure_ascii=False), now, trow["id"], user_id)
                        updated_templates += 1
        return {"articles": updated_articles, "templates": updated_templates, "total": updated_articles + updated_templates}

    async def delete_snippet(self, snippet_id: str, user_id: int) -> None:
        async with self.pool.acquire() as conn:
            if await conn.fetchval("DELETE FROM public.snippets WHERE id=$1 AND user_id=$2 RETURNING id", snippet_id, user_id) is None:
                raise NotFoundError("Шаблон или сниппет не найден")

    # --- Каналы, медиа, эмодзи ---

    async def list_channels(self, user_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM public.channels WHERE user_id=$1 ORDER BY created_at DESC", user_id)
        return [{"chat_id": int(r["chat_id"]), "title": r["title"], "username": r["username"], "created_at": _to_iso(r["created_at"])} for r in rows]

    async def upsert_channel(self, user_id: int, chat_id: int, title: str, username: str) -> dict[str, Any]:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("INSERT INTO public.channels (user_id, chat_id, title, username, created_at) VALUES ($1,$2,$3,$4,$5) ON CONFLICT (user_id, chat_id) DO UPDATE SET title=EXCLUDED.title, username=EXCLUDED.username RETURNING *", user_id, chat_id, title, username, now)
        return {"chat_id": int(row["chat_id"]), "title": row["title"], "username": row["username"], "created_at": _to_iso(row["created_at"])}

    async def delete_channel(self, user_id: int, chat_id: int) -> None:
        async with self.pool.acquire() as conn:
            if await conn.fetchval("DELETE FROM public.channels WHERE user_id=$1 AND chat_id=$2 RETURNING chat_id", user_id, chat_id) is None:
                raise NotFoundError("Канал не найден")

    async def list_media(self, user_id: int, *, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
        async with self.pool.acquire() as conn:
            total = int(await conn.fetchval("SELECT COUNT(*) FROM public.media_assets WHERE user_id=$1", user_id) or 0)
            rows = await conn.fetch("SELECT * FROM public.media_assets WHERE user_id=$1 ORDER BY created_at DESC LIMIT $2 OFFSET $3", user_id, limit, offset)
        return [self._row_to_media(r) for r in rows], total

    async def get_media(self, media_id: str, user_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM public.media_assets WHERE id=$1 AND user_id=$2", media_id, user_id)
        if row is None:
            raise NotFoundError("Медиафайл не найден")
        return self._row_to_media(row)

    async def get_media_by_ids(self, media_ids: list[str], user_id: int) -> dict[str, dict[str, Any]]:
        if not media_ids:
            return {}
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM public.media_assets WHERE user_id=$1 AND id=ANY($2::text[])", user_id, list(dict.fromkeys(media_ids)))
        return {r["id"]: self._row_to_media(r) for r in rows}

    async def create_media(self, *, user_id: int, media_kind: str, title: str, mime_type: str, telegram_file_id: str | None = None, local_filename: str | None = None, storage_key: str | None = None, file_size: int = 0) -> dict[str, Any]:
        mid, now = _new_media_id(), _utc_now()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("INSERT INTO public.media_assets (id, user_id, media_kind, title, mime_type, telegram_file_id, storage_key, file_size, created_at) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) RETURNING *", mid, user_id, media_kind, title, mime_type, telegram_file_id, storage_key or local_filename, file_size, now)
        return self._row_to_media(row)

    async def delete_media(self, media_id: str, user_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("DELETE FROM public.media_assets WHERE id=$1 AND user_id=$2 RETURNING *", media_id, user_id)
        if row is None:
            raise NotFoundError("Медиафайл не найден")
        return self._row_to_media(row)

    async def update_media_file_id(self, media_id: str, user_id: int, telegram_file_id: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE public.media_assets SET telegram_file_id=$1 WHERE id=$2 AND user_id=$3", telegram_file_id, media_id, user_id)

    async def upsert_emoji_pack(self, *, user_id: int, short_name: str, title: str, items: list[dict[str, Any]]) -> None:
        now = _utc_now()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("INSERT INTO public.custom_emoji_packs (user_id, short_name, title, created_at) VALUES ($1,$2,$3,$4) ON CONFLICT (user_id, short_name) DO UPDATE SET title=EXCLUDED.title", user_id, short_name, title, now)
                await conn.executemany(
                    "INSERT INTO public.custom_emoji_items (pack_short_name, custom_emoji_id, emoji, position, thumbnail_file_id, sticker_file_id, is_animated, is_video, needs_repainting) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT (pack_short_name, custom_emoji_id) DO UPDATE SET emoji=EXCLUDED.emoji, position=EXCLUDED.position, thumbnail_file_id=EXCLUDED.thumbnail_file_id, sticker_file_id=EXCLUDED.sticker_file_id, is_animated=EXCLUDED.is_animated, is_video=EXCLUDED.is_video, needs_repainting=EXCLUDED.needs_repainting",
                    [(short_name, i["custom_emoji_id"], i["emoji"], i["position"], i["thumbnail_file_id"], i["sticker_file_id"], i["is_animated"], i["is_video"], bool(i.get("needs_repainting", False))) for i in items],
                )
                await conn.execute("DELETE FROM public.custom_emoji_items WHERE pack_short_name=$1 AND NOT (custom_emoji_id=ANY($2::text[]))", short_name, [i["custom_emoji_id"] for i in items])

    async def list_emoji_packs_meta(self, user_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT short_name, title, created_at FROM public.custom_emoji_packs WHERE user_id=$1 ORDER BY created_at DESC", user_id)
        return [{"short_name": r["short_name"], "title": r["title"], "created_at": _to_iso(r["created_at"])} for r in rows]

    async def list_emoji_packs_with_items(self, user_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            pack_rows = await conn.fetch("SELECT short_name, title, created_at FROM public.custom_emoji_packs WHERE user_id=$1 ORDER BY created_at DESC", user_id)
            if not pack_rows:
                return []
            names = [r["short_name"] for r in pack_rows]
            item_rows = await conn.fetch("SELECT pack_short_name, custom_emoji_id, emoji, position, thumbnail_file_id, is_animated, is_video, needs_repainting FROM public.custom_emoji_items WHERE pack_short_name=ANY($1::text[]) ORDER BY position ASC", names)
        by_pack: dict[str, list[dict[str, Any]]] = {n: [] for n in names}
        for r in item_rows:
            by_pack[r["pack_short_name"]].append({"custom_emoji_id": r["custom_emoji_id"], "emoji": r["emoji"], "is_animated": bool(r["is_animated"]), "is_video": bool(r["is_video"]), "needs_repainting": bool(r["needs_repainting"]), "has_preview": bool(r["thumbnail_file_id"]) or (not r["is_animated"] and not r["is_video"])})
        return [{"short_name": r["short_name"], "title": r["title"], "created_at": _to_iso(r["created_at"]), "items": by_pack.get(r["short_name"], [])} for r in pack_rows]

    async def delete_emoji_pack(self, user_id: int, short_name: str) -> list[str]:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                deleted_name = await conn.fetchval("DELETE FROM public.custom_emoji_packs WHERE user_id=$1 AND LOWER(short_name)=LOWER($2) RETURNING short_name", user_id, short_name)
                if deleted_name is None:
                    raise NotFoundError("Пак эмодзи не найден")
                if int(await conn.fetchval("SELECT COUNT(*) FROM public.custom_emoji_packs WHERE short_name=$1", deleted_name) or 0) > 0:
                    return []
                removed = await conn.fetch("DELETE FROM public.custom_emoji_items WHERE pack_short_name=$1 RETURNING thumb_storage_key", deleted_name)
                return [str(r["thumb_storage_key"]) for r in removed if r["thumb_storage_key"]]

    async def get_emoji_item_by_id(self, custom_emoji_id: str) -> dict[str, Any] | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT custom_emoji_id, emoji, thumbnail_file_id, sticker_file_id, is_animated, is_video, needs_repainting, thumb_storage_key, thumb_mime_type FROM public.custom_emoji_items WHERE custom_emoji_id=$1 LIMIT 1", custom_emoji_id)
        return dict(row) if row is not None else None

    async def update_emoji_thumb_cache(self, custom_emoji_id: str, storage_key: str, mime_type: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE public.custom_emoji_items SET thumb_storage_key=$1, thumb_mime_type=$2 WHERE custom_emoji_id=$3", storage_key, mime_type, custom_emoji_id)