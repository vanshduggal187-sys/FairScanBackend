from collections.abc import Mapping, Sequence
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.schemas.common import ErrorDetail, ErrorResponse, FieldError
from app.services import ServiceError


class ErrorHandlers:
    """Turns every failure into {"error": {"code", "message"}} with the right status code.

    `busy_errors` mean "every database connection is in use" and `unavailable_errors` mean
    "the database did not answer": the app wiring (app/main.py) passes these exception types
    in, because this layer never imports app.database. Both become 503 with Retry-After.
    Anything unexpected becomes a plain 500; its details go to the server log, never to the client.
    """

    BUSY_MESSAGE = "The service is busy. Please try again in a moment."
    UNAVAILABLE_MESSAGE = "The service is temporarily unavailable. Please try again in a moment."
    INTERNAL_MESSAGE = "Something went wrong on our side. Please try again later."
    RETRY_AFTER_SECONDS = 2

    def __init__(
        self,
        busy_errors: Sequence[type[Exception]] = (),
        unavailable_errors: Sequence[type[Exception]] = (),
    ) -> None:
        self._busy_errors = tuple(busy_errors)
        self._unavailable_errors = tuple(unavailable_errors)

    def register(self, app: FastAPI) -> None:
        app.add_exception_handler(ServiceError, self.service_error)
        app.add_exception_handler(RequestValidationError, self.validation_error)
        app.add_exception_handler(HTTPException, self.http_error)
        app.add_exception_handler(Exception, self.unexpected)
        for error_type in self._busy_errors:
            app.add_exception_handler(error_type, self.busy)
        for error_type in self._unavailable_errors:
            app.add_exception_handler(error_type, self.unavailable)

    def service_error(self, request: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, ServiceError):  # registered only for ServiceError
            raise exc
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        fields = [FieldError(field=field, message=message) for field, message in exc.fields] or None
        return self._response(exc.status_code, exc.code, exc.message, fields=fields, headers=headers)

    def validation_error(self, request: Request, exc: Exception) -> JSONResponse:
        """422 that names each wrong field. The rejected values are left out: one may be a password."""
        if not isinstance(exc, RequestValidationError):
            raise exc
        fields = [
            FieldError(
                field=".".join(str(part) for part in error["loc"][1:]) or str(error["loc"][0]),
                message=error["msg"].removeprefix("Value error, "),
            )
            for error in exc.errors()
        ]
        return self._response(422, "VALIDATION_ERROR", "Some fields are missing or not valid.", fields=fields)

    def http_error(self, request: Request, exc: Exception) -> JSONResponse:
        """FastAPI's own errors, such as 404 for an unknown path and 405 for a wrong method."""
        if not isinstance(exc, HTTPException):
            raise exc
        return self._response(exc.status_code, HTTPStatus(exc.status_code).name, str(exc.detail), headers=exc.headers)

    def busy(self, request: Request, exc: Exception) -> JSONResponse:
        return self._response(503, "SERVICE_BUSY", self.BUSY_MESSAGE, headers=self._retry_after())

    def unavailable(self, request: Request, exc: Exception) -> JSONResponse:
        return self._response(503, "SERVICE_UNAVAILABLE", self.UNAVAILABLE_MESSAGE, headers=self._retry_after())

    def unexpected(self, request: Request, exc: Exception) -> JSONResponse:
        # The server logs the traceback itself after this answer is sent.
        return self._response(500, "INTERNAL_ERROR", self.INTERNAL_MESSAGE)

    def _retry_after(self) -> dict[str, str]:
        return {"Retry-After": str(self.RETRY_AFTER_SECONDS)}

    def _response(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        fields: list[FieldError] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> JSONResponse:
        body = ErrorResponse(error=ErrorDetail(code=code, message=message, fields=fields))
        return JSONResponse(status_code=status_code, content=body.model_dump(exclude_none=True), headers=headers)
