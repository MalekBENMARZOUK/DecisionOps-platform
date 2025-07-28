from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware

from decisionops import __version__
from decisionops.api.router import api_router
from decisionops.core.config import get_settings
from decisionops.core.error_handlers import install_exception_handlers
from decisionops.core.logging import configure_logging, get_logger
from decisionops.core.metrics import (
    CONTENT_TYPE_LATEST,
    render_metrics,
)
from decisionops.core.middleware import install_http_middleware
from decisionops.core.rate_limiter import get_rate_limiter
from decisionops.core.shutdown import ActiveRequestTracker

settings = get_settings()
configure_logging(settings.log_level, environment=settings.environment)
logger = get_logger(__name__)
request_tracker = ActiveRequestTracker()


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncGenerator[None, None]:
    logger.info(
        "lifecycle.startup",
        environment=settings.environment,
        api_prefix=settings.api_v1_prefix,
    )
    yield
    logger.info("lifecycle.shutdown_started")
    drained = await request_tracker.wait_until_idle(settings.graceful_shutdown_timeout_seconds)
    if not drained:
        logger.warning(
            "lifecycle.shutdown_drain_timed_out",
            timeout_seconds=settings.graceful_shutdown_timeout_seconds,
        )
    logger.info("lifecycle.shutdown_complete")


app = FastAPI(
    title=settings.app_name,
    version=__version__,
    lifespan=lifespan,
    docs_url="/docs" if not settings.is_production else None,
    redoc_url="/redoc" if not settings.is_production else None,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials="*" not in settings.allowed_origins,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["x-request-id"],
)
app.include_router(api_router, prefix=settings.api_v1_prefix)
_rate_limiter = get_rate_limiter(settings.redis_url)
install_exception_handlers(app, logger=logger, is_production=settings.is_production)
install_http_middleware(
    app,
    settings=settings,
    logger=logger,
    rate_limiter=_rate_limiter,
    request_tracker=request_tracker,
)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "service": settings.app_name,
        "version": __version__,
        "docs": "/docs",
        "metrics": "/metrics",
        "api_prefix": settings.api_v1_prefix,
    }


@app.get("/metrics")
def metrics() -> Response:
    return Response(content=render_metrics(), media_type=CONTENT_TYPE_LATEST)
