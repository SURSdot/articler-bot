"""Серверная валидация Telegram Mini App initData и подписанных токенов медиа."""

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Final
from urllib.parse import parse_qsl

from exceptions import AuthenticationError

WEB_APP_HMAC_KEY: Final[bytes] = b"WebAppData"
MEDIA_TOKEN_DOMAIN: Final[bytes] = b"MediaPreviewToken"
HEX_DIGEST_LEN: Final[int] = 64


@dataclass(frozen=True, slots=True)
class TelegramUser:
    """Аутентифицированный пользователь Telegram."""

    id: int
    first_name: str
    last_name: str
    username: str
    language_code: str


@dataclass(frozen=True, slots=True)
class ValidatedInitData:
    """Результат проверки initData."""

    user: TelegramUser
    auth_date: int
    start_param: str


def _derive_secret_key(bot_token: str, domain: bytes) -> bytes:
    return hmac.new(domain, bot_token.encode("utf-8"), hashlib.sha256).digest()


def validate_init_data(
    raw_init_data: str,
    bot_token: str,
    *,
    ttl_seconds: int,
    allowed_user_ids: frozenset[int] = frozenset(),
) -> ValidatedInitData:
    """Проверяет HMAC-SHA256 подпись Telegram.WebApp.initData и срок действия."""
    if not raw_init_data or not raw_init_data.strip():
        raise AuthenticationError("Отсутствуют данные авторизации Telegram")

    pairs = parse_qsl(raw_init_data, keep_blank_values=True, strict_parsing=False)
    if not pairs:
        raise AuthenticationError("Некорректный формат initData")

    data: dict[str, str] = {}
    for key, value in pairs:
        data[key] = value

    received_hash = data.pop("hash", "")
    if not received_hash or len(received_hash) != HEX_DIGEST_LEN:
        raise AuthenticationError("Некорректная подпись initData")

    check_string = "\n".join(f"{key}={data[key]}" for key in sorted(data))
    secret_key = _derive_secret_key(bot_token, WEB_APP_HMAC_KEY)
    expected_hash = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(expected_hash, received_hash.lower()):
        raise AuthenticationError("Подпись initData не прошла проверку")

    try:
        auth_date = int(data.get("auth_date", "0"))
    except ValueError as exc:
        raise AuthenticationError("Некорректное поле auth_date") from exc

    now = int(time.time())
    if auth_date <= 0 or (now - auth_date) > ttl_seconds or (auth_date - now) > 300:
        raise AuthenticationError("Срок действия сессии истёк — перезапустите Mini App")

    user_raw = data.get("user")
    if not user_raw:
        raise AuthenticationError("В initData отсутствует объект user")

    try:
        user_payload = json.loads(user_raw)
        user = TelegramUser(
            id=int(user_payload["id"]),
            first_name=str(user_payload.get("first_name", "")),
            last_name=str(user_payload.get("last_name", "")),
            username=str(user_payload.get("username", "")),
            language_code=str(user_payload.get("language_code", "ru")),
        )
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise AuthenticationError("Некорректные данные пользователя в initData") from exc

    if allowed_user_ids and user.id not in allowed_user_ids:
        raise AuthenticationError("Доступ к редактору ограничен", status_code=403, error_code="user_not_allowed")

    return ValidatedInitData(
        user=user,
        auth_date=auth_date,
        start_param=str(data.get("start_param", "")),
    )


def create_media_access_token(media_id: str, user_id: int, bot_token: str, *, ttl_seconds: int) -> str:
    """Создаёт короткоживущий HMAC-токен для безопасного превью медиафайлов в <img>/<video>."""
    expires_at = int(time.time()) + ttl_seconds
    payload = f"{media_id}:{user_id}:{expires_at}".encode("utf-8")
    secret_key = _derive_secret_key(bot_token, MEDIA_TOKEN_DOMAIN)
    signature = hmac.new(secret_key, payload, hashlib.sha256).hexdigest()
    raw = f"{media_id}:{user_id}:{expires_at}:{signature}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def verify_media_access_token(token: str, media_id: str, bot_token: str) -> int:
    """Проверяет токен доступа к медиафайлу и возвращает user_id владельца."""
    if not token:
        raise AuthenticationError("Отсутствует токен доступа к медиа")
    padded = token + "=" * (-len(token) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        tok_media_id, tok_user_id_str, tok_expires_str, tok_sig = decoded.split(":")
        tok_user_id = int(tok_user_id_str)
        tok_expires = int(tok_expires_str)
    except (ValueError, UnicodeDecodeError) as exc:
        raise AuthenticationError("Некорректный токен медиа") from exc

    if tok_media_id != media_id:
        raise AuthenticationError("Токен не соответствует медиафайлу")
    if int(time.time()) > tok_expires:
        raise AuthenticationError("Срок действия ссылки на медиа истёк")

    payload = f"{tok_media_id}:{tok_user_id}:{tok_expires}".encode("utf-8")
    secret_key = _derive_secret_key(bot_token, MEDIA_TOKEN_DOMAIN)
    expected_sig = hmac.new(secret_key, payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_sig, tok_sig):
        raise AuthenticationError("Подпись токена медиа недействительна")
    return tok_user_id