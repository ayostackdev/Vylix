from __future__ import annotations

import logging
import time
import uuid

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.core.logging import request_id_var

logger = logging.getLogger("vylix.access")


class AccessLogMiddleware(BaseHTTPMiddleware):
    """Structured JSON access log with request timing.

    Every HTTP request produces one log line like:
    {"message":"access","method":"POST","path":"/api/v1/materials/upload","status":201,"duration_ms":342.1,"request_id":"...","user_id":"..."}
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get("x-request-id", uuid.uuid4().hex[:12])
        token = request_id_var.set(request_id)
        start = time.perf_counter()

        try:
            try:
                response = await call_next(request)
            except Exception:
                duration_ms = (time.perf_counter() - start) * 1000
                logger.error(
                    "access",
                    extra={
                        "method": request.method,
                        "path": request.url.path,
                        "query": str(request.query_params) if request.query_params else None,
                        "status": 500,
                        "duration_ms": round(duration_ms, 1),
                        "error": True,
                    },
                )
                raise

            duration_ms = (time.perf_counter() - start) * 1000
            user_id = getattr(request.state, "user_id", None) or ""

            log_extra = {
                "method": request.method,
                "path": request.url.path,
                "query": str(request.query_params) if request.query_params else None,
                "status": response.status_code,
                "duration_ms": round(duration_ms, 1),
            }
            if user_id:
                log_extra["user_id"] = user_id

            response.headers["x-request-id"] = request_id

            if response.status_code >= 500:
                logger.error("access", extra=log_extra)
            elif response.status_code >= 400:
                logger.warning("access", extra=log_extra)
            else:
                logger.info("access", extra=log_extra)

            return response
        finally:
            request_id_var.reset(token)
