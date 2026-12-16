"""Payline API entry point.

Run locally:  uv run python -m uvicorn app.main:app --reload
"""

import logging
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import answers, events, health, whoami
from app.config import get_settings
from app.core.logging import RequestLogMiddleware, configure_logging
from app.db.connection import close_pool, open_pool


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    open_pool(settings)
    try:
        yield
    finally:
        close_pool()


app = FastAPI(
    title="Payline",
    description="Answers supplier payment-terms questions with cited evidence.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(RequestLogMiddleware)

_error_log = logging.getLogger("payline.errors")


# Safety net for database failures outside the ingest handler (e.g. during the
# credential lookup): always a fast, machine-readable answer, never a hang or HTML.
@app.exception_handler(psycopg.OperationalError)
@app.exception_handler(psycopg.InterfaceError)
async def database_unavailable(request: Request, exc: Exception) -> JSONResponse:
    _error_log.error("database unavailable", exc_info=exc, extra={"fields": {"path": request.url.path}})
    return JSONResponse(status_code=503, headers={"Retry-After": "1"}, content={
        "status": "error", "reason": "database_unavailable", "retryable": True})


@app.exception_handler(psycopg.Error)
async def database_error(request: Request, exc: Exception) -> JSONResponse:
    _error_log.error("database error", exc_info=exc, extra={"fields": {"path": request.url.path}})
    return JSONResponse(status_code=500, content={"status": "error", "reason": "internal_error", "retryable": True})

app.include_router(health.router)
app.include_router(whoami.router)
app.include_router(events.router)
app.include_router(answers.router)
