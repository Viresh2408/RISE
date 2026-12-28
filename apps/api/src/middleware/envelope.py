"""Middleware and exception handlers for standard response envelope."""

import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from mcp_client.lock import ResourceLockUnavailableError

STATUS_CODE_TO_ERROR_CODE = {
    400: "VALIDATION_ERROR",
    401: "UNAUTHORIZED",
    403: "RISK_POLICY_VIOLATION",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "ACTION_PLAN_CHANGED",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    503: "INTEGRATION_UNAVAILABLE",
}


def build_meta(request_id: Optional[str] = None, next_cursor: Optional[str] = None) -> dict[str, Any]:
    meta = {
        "request_id": request_id or str(uuid.uuid4()),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if next_cursor is not None:
        meta["next_cursor"] = next_cursor
    return meta


def build_response(data: Any = None, meta: Optional[dict[str, Any]] = None, error: Optional[dict[str, Any]] = None, status_code: int = 200) -> JSONResponse:
    if meta is None:
        meta = build_meta()
    body = {
        "data": data,
        "meta": meta,
        "error": error,
    }
    return JSONResponse(status_code=status_code, content=body)


async def http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    meta = build_meta(request_id=request_id)

    http_exc = exc if isinstance(exc, StarletteHTTPException) else StarletteHTTPException(status_code=500, detail=str(exc))
    code = STATUS_CODE_TO_ERROR_CODE.get(http_exc.status_code, "UNKNOWN_ERROR")
    message = str(http_exc.detail)
    details: dict[str, Any] = {}

    if isinstance(http_exc.detail, dict):
        code = http_exc.detail.get("code", code)
        message = http_exc.detail.get("message", str(http_exc.detail))
        details = http_exc.detail.get("details", {})

    headers: dict[str, str] = {}
    if http_exc.status_code == status.HTTP_405_METHOD_NOT_ALLOWED:
        headers["Allow"] = getattr(http_exc, "headers", {}).get("Allow", "GET, POST, PATCH, PUT, DELETE")

    error_obj = {
        "code": code,
        "message": message,
        "details": details,
    }

    return JSONResponse(
        status_code=http_exc.status_code,
        headers=headers if headers else None,
        content={
            "data": None,
            "meta": meta,
            "error": error_obj,
        },
    )


async def validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    meta = build_meta(request_id=request_id)
    val_exc = exc if isinstance(exc, RequestValidationError) else None

    error_obj = {
        "code": "VALIDATION_ERROR",
        "message": "Request body failed schema validation",
        "details": {"errors": val_exc.errors() if val_exc is not None else []},
    }

    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "data": None,
            "meta": meta,
            "error": error_obj,
        },
    )


async def resource_lock_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    lock_exc = exc if isinstance(exc, ResourceLockUnavailableError) else ResourceLockUnavailableError("resource")
    return await http_exception_handler(request, StarletteHTTPException(
        status_code=lock_exc.status_code,
        detail={"code": lock_exc.code, "message": "Distributed resource locking is unavailable", "details": {}},
    ))
