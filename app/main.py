"""FastAPI application entry point for Lost & Found Detective."""

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Dict, Optional

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import Settings, get_settings
from app.constants import APP_TITLE, APP_VERSION
from app.dependencies import AppContainer, build_container
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.security import SecurityHeadersMiddleware
from app.routers.api import router as api_router
from app.routers.pages import router as pages_router
from app.services.demo_service import ensure_demo_seeded_if_empty
from app.services.image_service import resolve_writable_upload_dir
from app.services.logging_service import configure_logging

STATIC_DIR = Path(__file__).resolve().parent / "static"
logger = logging.getLogger(__name__)


def create_app(
    settings: Optional[Settings] = None,
    container_override: Optional[AppContainer] = None,
) -> FastAPI:
    """Create and configure the FastAPI application, middleware, routes, and startup lifecycle."""
    configure_logging()
    cfg = settings or get_settings()
    container = container_override or build_container(cfg)
    upload_dir = resolve_writable_upload_dir(cfg.local_upload_dir)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.container = container
        if cfg.auto_seed_on_startup:
            try:
                await ensure_demo_seeded_if_empty(container.repo, container.orchestrator)
            except Exception as exc:
                logger.warning("Startup auto-seed skipped due to error: %s", exc)
        yield

    application = FastAPI(title=APP_TITLE, version=APP_VERSION, lifespan=lifespan)
    application.state.container = container
    _register_middleware_and_routes(application, cfg, container, upload_dir)
    return application


def _register_middleware_and_routes(
    application: FastAPI,
    cfg: Settings,
    container: AppContainer,
    upload_dir: Path,
) -> None:
    """Attach security middleware, static/upload mounts, routers, and /health endpoint."""
    application.add_middleware(SecurityHeadersMiddleware)
    application.add_middleware(
        RateLimitMiddleware,
        max_requests=cfg.rate_limit_requests,
        window_seconds=cfg.rate_limit_window_seconds,
    )
    application.mount(
        "/static", StaticFiles(directory=str(STATIC_DIR), check_dir=False), name="static"
    )
    application.mount(
        "/uploads", StaticFiles(directory=str(upload_dir), check_dir=False), name="uploads"
    )
    application.include_router(pages_router)
    application.include_router(api_router)

    @application.get("/health", tags=["health"])
    async def root_health() -> Dict[str, object]:
        """Return service health, active storage backend, and Gemini availability."""
        return {
            "status": "ok",
            "storage_backend": container.repo.backend_name,
            "gemini_configured": container.gemini.is_configured,
        }


app = create_app()
