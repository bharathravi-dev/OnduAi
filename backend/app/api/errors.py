"""One error format for the whole API (specification section 11). Stack traces never leave the server."""

import logging
import uuid

from flask import Flask, Response, g, jsonify, make_response
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError
from werkzeug.exceptions import HTTPException

from app.schemas.contracts import pydantic_details

log = logging.getLogger("onduai.api")
CODES = {
    400: "MALFORMED_REQUEST",
    401: "AUTH_REQUIRED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    413: "TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMIT",
    503: "DEPENDENCY_UNAVAILABLE",
}


class ApiError(Exception):
    def __init__(self, status: int, message: str, *, code: str | None = None, retryable: bool = False):
        super().__init__(message)
        self.status, self.message, self.retryable = status, message, retryable
        self.code = code or CODES.get(status, "ERROR")


def error_response(
    status: int, code: str, message: str, details: list[dict[str, str]] | None = None, retryable: bool = False
) -> Response:
    body = {
        "code": code,
        "message": message,
        "details": details or [],
        "traceId": g.get("trace_id") or uuid.uuid4().hex,
        "retryable": retryable,
    }
    response = make_response(jsonify(error=body), status)
    if status == 401:
        response.headers["WWW-Authenticate"] = "Bearer"
    return response


def validation_response(exc: ValidationError) -> Response:
    return error_response(422, "VALIDATION_ERROR", "Invalid request", pydantic_details(exc))


def register(app: Flask) -> None:
    @app.errorhandler(ApiError)
    def _api(exc: ApiError) -> Response:
        return error_response(exc.status, exc.code, exc.message, retryable=exc.retryable)

    @app.errorhandler(HTTPException)
    def _http(exc: HTTPException) -> Response:
        status = exc.code or 500
        return error_response(status, CODES.get(status, "ERROR"), exc.name)

    @app.errorhandler(OperationalError)
    def _database(exc: OperationalError) -> Response:
        log.error("database unavailable", extra={"trace_id": g.get("trace_id")})
        return error_response(503, CODES[503], "The database is unavailable", retryable=True)

    @app.errorhandler(Exception)
    def _unexpected(exc: Exception) -> Response:
        log.exception("unexpected error", extra={"trace_id": g.get("trace_id")})
        return error_response(500, "INTERNAL_ERROR", "Something went wrong on the server")
