"""Хранилище медиафайлов: Supabase Storage с проверкой ключа/бакета при старте и защитой от эфемерного диска."""

import logging
import os
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

import aiohttp

from config import DEFAULT_STORAGE_USER_AGENT, Settings
from exceptions import AppError, NotFoundError

logger = logging.getLogger(__name__)


class MediaStorage(Protocol):
    """Интерфейс объектного хранилища медиафайлов."""

    async def startup(self) -> None: ...
    async def shutdown(self) -> None: ...
    async def upload(self, storage_key: str, content: bytes, mime_type: str) -> None: ...
    async def download(self, storage_key: str) -> bytes: ...
    async def delete(self, storage_key: str) -> None: ...


class SupabaseMediaStorage:
    """Клиент Supabase Storage REST API с health-check при старте."""

    def __init__(self, settings: Settings) -> None:
        self._base_url = settings.supabase_url.rstrip("/")
        self._secret_key = settings.supabase_secret_key
        self._bucket = settings.supabase_storage_bucket
        self._require = settings.require_supabase_storage
        self._timeout = float(settings.request_timeout_seconds)
        self._session: aiohttp.ClientSession | None = None

    def _auth_headers(self) -> dict[str, str]:
        headers = {
            "apikey": self._secret_key,
            "User-Agent": DEFAULT_STORAGE_USER_AGENT,
        }
        if not self._secret_key.startswith("sb_secret_"):
            headers["Authorization"] = f"Bearer {self._secret_key}"
        return headers

    def _bucket_url(self) -> str:
        return f"{self._base_url}/storage/v1/bucket/{quote(self._bucket, safe='')}"

    def _object_url(self, storage_key: str) -> str:
        safe_bucket = quote(self._bucket, safe="")
        safe_key = quote(storage_key, safe="/")
        return f"{self._base_url}/storage/v1/object/{safe_bucket}/{safe_key}"

    async def _verify_bucket_access(self) -> None:
        if self._session is None:
            return
        try:
            async with self._session.get(self._bucket_url(), headers=self._auth_headers()) as resp:
                if resp.status == 200:
                    logger.info("Supabase Storage проверен: бакет '%s' доступен", self._bucket)
                    return
                body = (await resp.text())[:200]
                if resp.status in {401, 403}:
                    msg = f"Supabase Storage: неверный SUPABASE_SECRET_KEY или недостаточно прав ({resp.status}): {body}"
                elif resp.status in {400, 404}:
                    msg = f"Supabase Storage: бакет '{self._bucket}' не найден ({resp.status}): {body}"
                else:
                    msg = f"Supabase Storage вернул HTTP {resp.status} при проверке бакета: {body}"
        except aiohttp.ClientError as exc:
            msg = f"Supabase Storage недоступен при старте: {exc}"

        if self._require:
            raise RuntimeError(msg)
        logger.error(msg)

    async def startup(self) -> None:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self._timeout))
        await self._verify_bucket_access()

    async def shutdown(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            raise RuntimeError("Сессия SupabaseMediaStorage не инициализирована")
        return self._session

    async def upload(self, storage_key: str, content: bytes, mime_type: str) -> None:
        headers = {**self._auth_headers(), "Content-Type": mime_type, "x-upsert": "true"}
        async with self.session.post(self._object_url(storage_key), data=content, headers=headers) as resp:
            if resp.status >= 400:
                detail = await resp.text()
                raise AppError(
                    f"Ошибка загрузки файла в Supabase Storage ({resp.status}): {detail[:200]}",
                    status_code=502,
                    error_code="storage_upload_failed",
                )

    async def download(self, storage_key: str) -> bytes:
        async with self.session.get(self._object_url(storage_key), headers=self._auth_headers()) as resp:
            if resp.status == 404:
                raise NotFoundError("Файл не найден в Supabase Storage")
            if resp.status >= 400:
                detail = await resp.text()
                raise AppError(
                    f"Ошибка чтения файла из Supabase Storage ({resp.status}): {detail[:200]}",
                    status_code=502,
                    error_code="storage_download_failed",
                )
            return await resp.read()

    async def delete(self, storage_key: str) -> None:
        async with self.session.delete(self._object_url(storage_key), headers=self._auth_headers()) as resp:
            if resp.status not in {200, 204, 404}:
                detail = await resp.text()
                raise AppError(
                    f"Ошибка удаления файла из Supabase Storage ({resp.status}): {detail[:200]}",
                    status_code=502,
                    error_code="storage_delete_failed",
                )


class LocalMediaStorage:
    """Файловый fallback для локальной разработки без Supabase Storage."""

    def __init__(self, root_dir: Path) -> None:
        self._root_dir = root_dir.resolve()

    def _safe_path(self, storage_key: str) -> Path:
        target = (self._root_dir / storage_key).resolve()
        if self._root_dir not in target.parents:
            raise AppError("Недопустимый путь файла", status_code=400, error_code="invalid_storage_key")
        return target

    async def startup(self) -> None:
        self._root_dir.mkdir(parents=True, exist_ok=True)

    async def shutdown(self) -> None:
        return None

    async def upload(self, storage_key: str, content: bytes, mime_type: str) -> None:
        path = self._safe_path(storage_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    async def download(self, storage_key: str) -> bytes:
        path = self._safe_path(storage_key)
        if not path.is_file():
            raise NotFoundError("Файл не найден")
        return path.read_bytes()

    async def delete(self, storage_key: str) -> None:
        self._safe_path(storage_key).unlink(missing_ok=True)


def create_media_storage(settings: Settings) -> MediaStorage:
    """Выбирает реализацию хранилища и предупреждает об эфемерном диске на HF Spaces."""
    if settings.use_supabase_storage:
        logger.info("Хранилище медиа: Supabase Storage (bucket=%s)", settings.supabase_storage_bucket)
        return SupabaseMediaStorage(settings)

    missing = [
        name
        for name, val in (
            ("SUPABASE_URL", settings.supabase_url),
            ("SUPABASE_SECRET_KEY", settings.supabase_secret_key),
            ("SUPABASE_STORAGE_BUCKET", settings.supabase_storage_bucket),
        )
        if not val
    ]
    if settings.require_supabase_storage:
        raise RuntimeError(
            f"REQUIRE_SUPABASE_STORAGE=true, но не заданы переменные: {', '.join(missing)}"
        )

    media_dir = settings.resolved_media_dir
    if os.getenv("SPACE_ID"):
        logger.warning(
            "ВНИМАНИЕ: запуск на Hugging Face Spaces без Supabase Storage (не заданы: %s). "
            "Используется эфемерный диск %s — файлы пропадут при перезапуске контейнера!",
            ", ".join(missing),
            media_dir,
        )
    else:
        logger.info("Хранилище медиа: локальный диск (%s)", media_dir)

    return LocalMediaStorage(media_dir)