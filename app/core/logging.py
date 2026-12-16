"""Structured (JSON) logging.

Policy: never log Authorization headers, tokens, request bodies or excerpts.
Log only identifiers and outcomes (request id, company, event id, status, timing).
"""

import json
import logging
import sys
import time
import uuid
from datetime import datetime, timezone

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        # Callers attach safe fields with logger.info("...", extra={"fields": {...}}).
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            entry.update(fields)
        if record.exc_info:
            # Exception class only: messages from the DB driver can echo SQL parameters.
            entry["error"] = record.exc_info[0].__name__ if record.exc_info[0] else None
        return json.dumps(entry)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
    # Uvicorn's access log prints full request lines; we log requests ourselves.
    logging.getLogger("uvicorn.access").disabled = True


# --- Request logging -------------------------------------------------------
_request_log = logging.getLogger("payline.request")


class RequestLogMiddleware(BaseHTTPMiddleware):
    """One log line per request: id, method, path, status, duration, and the
    caller's identity/company once authenticated. Never headers or bodies."""

    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        request.state.request_id = request_id
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            principal = getattr(request.state, "principal", None)
            fields = {
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            }
            if principal is not None:
                fields["identity"] = principal.identity
                fields["company"] = principal.company_id
            _request_log.info("request", extra={"fields": fields})
