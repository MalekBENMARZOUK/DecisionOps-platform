from __future__ import annotations

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from structlog.stdlib import BoundLogger

from decisionops.core.exceptions import DecisionOpsError
from decisionops.core.http import apply_security_headers, domain_error_status
from decisionops.core.metrics import DOMAIN_ERRORS, UNHANDLED_EXCEPTIONS


def install_exception_handlers(
    app: FastAPI,
    *,
    logger: BoundLogger,
    is_production: bool,
) -> None:
    @app.exception_handler(DecisionOpsError)
    async def handle_domain_error(request: Request, exc: DecisionOpsError) -> JSONResponse:
        DOMAIN_ERRORS.labels(error_type=exc.__class__.__name__).inc()
        logger.warning(
            "request.domain_error",
            error_type=exc.__class__.__name__,
            detail=str(exc),
            path=request.url.path,
        )
        response = JSONResponse(
            status_code=domain_error_status(exc),
            content={"detail": str(exc), "error_type": exc.__class__.__name__},
        )
        apply_security_headers(response, is_production=is_production)
        return response

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        UNHANDLED_EXCEPTIONS.labels(exception_type=exc.__class__.__name__).inc()
        logger.exception(
            "request.unhandled_error",
            error_type=exc.__class__.__name__,
            path=request.url.path,
        )
        response = JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": "Internal server error",
                "error_type": "InternalServerError",
            },
        )
        apply_security_headers(response, is_production=is_production)
        return response