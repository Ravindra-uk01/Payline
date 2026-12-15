"""Payline API entry point.

Run locally:  uv run uvicorn app.main:app --reload
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import health
from app.config import get_settings
from app.core.logging import configure_logging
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

app.include_router(health.router)
# Phase 1+: app.include_router(events.router); app.include_router(answers.router)
