"""FastAPI application entry point for Lost & Found Detective."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import Settings, get_settings
from app.constants import APP_TITLE, APP_VERSION
from app.dependencies import AppContainer, build_container
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.security import SecurityHeadersMiddleware
from app.routers.api import router as api_router
from app.routers.pages import router as pages_router

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(
    settings: Settings | None = None,
    container_override: AppContainer | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings or get_settings()
    container = container_override or build_container(cfg)

    upload_dir = Path(cfg.local_upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    STATIC_DIR.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.container = container
        yield

    application = FastAPI(
        title=APP_TITLE,
        version=APP_VERSION,
        lifespan=lifespan,
    )
    application.state.container = container

    application.add_middleware(SecurityHeadersMiddleware)
    application.add_middleware(
        RateLimitMiddleware,
        max_requests=cfg.rate_limit_requests,
        window_seconds=cfg.rate_limit_window_seconds,
    )

    application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    application.mount("/uploads", StaticFiles(directory=str(upload_dir)), name="uploads")

    application.include_router(pages_router)
    application.include_router(api_router)

    @application.get("/health", tags=["health"])
    async def root_health() -> dict:
        return {
            "status": "ok",
            "storage_backend": container.repo.backend_name,
            "gemini_configured": container.gemini.is_configured,
        }

    return application


app = create_app()
