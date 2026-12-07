"""Consistent error objects: {"error": {code, message, details, request_id}}."""
import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from app.jsonutil import to_json as jsonable_encoder
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("atms.errors")


class AppError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, details: Any = None, headers: dict | None = None):
        self.code, self.message, self.status, self.details, self.headers = code, message, status, details, headers or {}
        super().__init__(message)


class NotFound(AppError):
    def __init__(self, what: str = "Resource"):
        super().__init__("not_found", f"{what} not found", 404)


class Forbidden(AppError):
    def __init__(self, msg: str = "You do not have permission to do that"):
        super().__init__("forbidden", msg, 403)


class BusinessRule(AppError):
    def __init__(self, msg: str, status: int = 422, details: Any = None):
        super().__init__("business_rule", msg, status, details)


def _body(request: Request, code: str, message: str, details: Any = None) -> dict:
    return jsonable_encoder({"error": {"code": code, "message": message, "details": details, "request_id": getattr(request.state, "request_id", None)}})


def register_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        return JSONResponse(_body(request, exc.code, exc.message, exc.details), status_code=exc.status, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        details = []
        for e in exc.errors():
            loc = [str(p) for p in e.get("loc", []) if p not in ("body", "query", "path", "header")]
            details.append({"field": ".".join(loc), "message": str(e.get("msg", "invalid")).removeprefix("Value error, ")})
        msg = details[0]["message"] if len(details) == 1 else "Request validation failed"
        return JSONResponse(_body(request, "validation_error", msg, details), status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        code = {401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed", 429: "rate_limited"}.get(exc.status_code, "http_error")
        return JSONResponse(_body(request, code, str(exc.detail)), status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        # Never leak internals or payment data; log type + request id only.
        log.error("unhandled error type=%s request_id=%s", type(exc).__name__, getattr(request.state, "request_id", None), exc_info=True)
        return JSONResponse(_body(request, "server_error", "An unexpected error occurred"), status_code=500)
