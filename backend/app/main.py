from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.bookings import router as bookings_router
from app.api.events import router as events_router
from app.api.health import router as health_router
from app.api.holds import router as holds_router
from app.api.payments import router as payments_router
from app.api.ws import router as ws_router
from app.core.config import settings
from app.core.db import dispose_engine
from app.realtime.manager import manager as realtime_manager
from app.realtime.publisher import close_publisher, init_publisher
from app.realtime.subscriber import start_subscriber


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_publisher()
    subscriber = start_subscriber(realtime_manager)
    try:
        yield
    finally:
        await subscriber.stop()
        await close_publisher()
        await dispose_engine()


def create_app() -> FastAPI:
    expose_docs = settings.app_env != "production"
    app = FastAPI(
        title="SlotLock API",
        version="0.1.0",
        description="Concurrency-safe seat booking platform.",
        lifespan=lifespan,
        docs_url="/docs" if expose_docs else None,
        redoc_url="/redoc" if expose_docs else None,
        openapi_url="/openapi.json" if expose_docs else None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(events_router)
    app.include_router(holds_router)
    app.include_router(bookings_router)
    app.include_router(payments_router)
    app.include_router(ws_router)
    return app


app = create_app()
