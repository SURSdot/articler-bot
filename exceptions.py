"""Доменные исключения для централизованной обработки ошибок."""

from http import HTTPStatus


class AppError(Exception):
    """Базовая ошибка приложения с HTTP-кодом и машиночитаемым кодом."""

    status_code: int = HTTPStatus.INTERNAL_SERVER_ERROR
    error_code: str = "internal_error"

    def __init__(self, message: str, *, status_code: int | None = None, error_code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code


class AuthenticationError(AppError):
    status_code = HTTPStatus.UNAUTHORIZED
    error_code = "authentication_failed"


class ForbiddenError(AppError):
    status_code = HTTPStatus.FORBIDDEN
    error_code = "forbidden"


class NotFoundError(AppError):
    status_code = HTTPStatus.NOT_FOUND
    error_code = "not_found"


class ValidationError(AppError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "validation_error"


class TelegramPublishError(AppError):
    status_code = HTTPStatus.BAD_GATEWAY
    error_code = "telegram_publish_error"