from __future__ import annotations

from fastapi import Request, Response, status

from decisionops.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    DecisionOpsError,
    DispatchError,
    InvalidRequestError,
    JobNotFoundError,
    ModelRegistryError,
)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "X-XSS-Protection": "1; mode=block",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
    "Cache-Control": "no-store",
}

SKIP_RATE_LIMIT_PATHS = frozenset({"/", "/metrics", "/docs", "/redoc", "/openapi.json"})


def route_path(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", request.url.path)


def apply_security_headers(response: Response, *, is_production: bool) -> None:
    for header_name, header_value in SECURITY_HEADERS.items():
        response.headers[header_name] = header_value
    if is_production:
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"


def domain_error_status(exc: DecisionOpsError) -> int:
    if isinstance(exc, AuthenticationError):
        return status.HTTP_401_UNAUTHORIZED
    if isinstance(exc, AuthorizationError):
        return status.HTTP_403_FORBIDDEN
    if isinstance(exc, JobNotFoundError):
        return status.HTTP_404_NOT_FOUND
    if isinstance(exc, (InvalidRequestError, ModelRegistryError)):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    if isinstance(exc, ConflictError):
        return status.HTTP_409_CONFLICT
    if isinstance(exc, DispatchError):
        return status.HTTP_503_SERVICE_UNAVAILABLE
    return status.HTTP_400_BAD_REQUEST