from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request, Response, status
from fastapi.responses import JSONResponse
from starlette.types import Message
from structlog.contextvars import bind_contextvars, clear_contextvars
from structlog.stdlib import BoundLogger

from decisionops.core.config import Settings
from decisionops.core.http import SKIP_RATE_LIMIT_PATHS, apply_security_headers, route_path
from decisionops.core.metrics import HTTP_REQUEST_DURATION, HTTP_REQUESTS, RATE_LIMITED_REQUESTS
from decisionops.core.rate_limiter import MemoryRateLimiter, RedisRateLimiter
from decisionops.core.shutdown import ActiveRequestTracker

RateLimiter = MemoryRateLimiter | RedisRateLimiter


class RequestBodyTooLargeError(Exception):
    pass


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _rate_limit_keys(request: Request) -> list[str]:
    keys = [f"ip:{_client_ip(request)}"]
    api_key = request.headers.get("x-api-key")
    if api_key:
        fingerprint = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
        keys.append(f"api-key:{fingerprint}")
    return keys


def _request_with_body_limit(request: Request, max_body_bytes: int) -> Request:
    received_bytes = 0
    receive = request.receive

    async def limited_receive() -> Message:
        nonlocal received_bytes
        message = await receive()
        if message["type"] == "http.request":
            body = message.get("body", b"")
            if isinstance(body, bytes):
                received_bytes += len(body)
                if received_bytes > max_body_bytes:
                    raise RequestBodyTooLargeError
        return message

    return Request(request.scope, limited_receive)


async def _call_next_with_timeout(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
    timeout_seconds: int,
) -> Response:
    return await asyncio.wait_for(call_next(request), timeout=timeout_seconds)


def install_http_middleware(
    app: FastAPI,
    *,
    settings: Settings,
    logger: BoundLogger,
    rate_limiter: RateLimiter,
    request_tracker: ActiveRequestTracker,
) -> None:
    @app.middleware("http")
    async def request_context_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("x-request-id", str(uuid4()))
        started_at = perf_counter()
        response: Response
        bind_contextvars(request_id=request_id, path=request.url.path, method=request.method)
        logger.info("request.received")
        request_tracker.request_started()

        try:
            full_path = request.url.path
            if full_path not in SKIP_RATE_LIMIT_PATHS and not full_path.endswith("/health/live"):
                for client_key in _rate_limit_keys(request):
                    if not rate_limiter.check(client_key, settings.rate_limit_per_minute):
                        RATE_LIMITED_REQUESTS.inc()
                        logger.warning("request.rate_limited", client_key=client_key)
                        response = JSONResponse(
                            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            content={"detail": "Rate limit exceeded. Try again later."},
                        )
                        response.headers["Retry-After"] = "60"
                        apply_security_headers(response, is_production=settings.is_production)
                        response.headers["x-request-id"] = request_id
                        return response

            content_length_header = request.headers.get("content-length")
            try:
                if content_length_header is not None:
                    content_length = int(content_length_header)
                    if content_length < 0:
                        response = JSONResponse(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            content={"detail": "Invalid Content-Length header"},
                        )
                    elif content_length > settings.max_request_body_bytes:
                        response = JSONResponse(
                            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                            content={"detail": "Request body is too large"},
                        )
                    else:
                        response = await _call_next_with_timeout(
                            _request_with_body_limit(request, settings.max_request_body_bytes),
                            call_next,
                            settings.request_timeout_seconds,
                        )
                else:
                    response = await _call_next_with_timeout(
                        _request_with_body_limit(request, settings.max_request_body_bytes),
                        call_next,
                        settings.request_timeout_seconds,
                    )
            except ValueError:
                response = JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={"detail": "Invalid Content-Length header"},
                )
            except RequestBodyTooLargeError:
                response = JSONResponse(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    content={"detail": "Request body is too large"},
                )
            except TimeoutError:
                logger.warning(
                    "request.timed_out",
                    timeout_seconds=settings.request_timeout_seconds,
                )
                response = JSONResponse(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    content={"detail": "Request timed out"},
                )

            duration_seconds = perf_counter() - started_at
            resolved_route_path = route_path(request)
            HTTP_REQUEST_DURATION.labels(
                method=request.method,
                path=resolved_route_path,
            ).observe(duration_seconds)
            HTTP_REQUESTS.labels(
                method=request.method,
                path=resolved_route_path,
                status_code=str(response.status_code),
            ).inc()
            logger.info(
                "request.completed",
                status_code=response.status_code,
                duration_ms=round(duration_seconds * 1000, 2),
            )

            apply_security_headers(response, is_production=settings.is_production)
            response.headers["x-request-id"] = request_id
            return response
        finally:
            request_tracker.request_finished()
            clear_contextvars()
