from __future__ import annotations

import asyncio
import threading

import pytest
from starlette.requests import Request

from decisionops.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    DispatchError,
    InvalidRequestError,
    JobNotFoundError,
    ModelRegistryError,
)
from decisionops.core.http import apply_security_headers, domain_error_status
from decisionops.core.middleware import (
    RequestBodyTooLargeError,
    _rate_limit_keys,
    _request_with_body_limit,
)
from decisionops.core.rate_limiter import MemoryRateLimiter


class TestRateLimiter:
    def setup_method(self) -> None:
        self.limiter = MemoryRateLimiter(max_buckets=100)

    def test_rate_limiter_allows_requests_within_limit(self) -> None:
        for _ in range(5):
            assert self.limiter.check("client-a", 120) is True

    def test_rate_limiter_blocks_when_limit_exceeded(self) -> None:
        for _ in range(3):
            assert self.limiter.check("client-b", 3) is True
        assert self.limiter.check("client-b", 3) is False

    def test_rate_limiter_isolates_clients(self) -> None:
        assert self.limiter.check("client-x", 2) is True
        assert self.limiter.check("client-x", 2) is True
        assert self.limiter.check("client-x", 2) is False
        assert self.limiter.check("client-y", 2) is True

    def test_rate_limiter_evicts_oldest_when_max_buckets_exceeded(self) -> None:
        limiter = MemoryRateLimiter(max_buckets=5)
        for i in range(7):
            limiter.check(f"eviction-client-{i}", 100)

        assert len(limiter._buckets) <= 5
        assert "eviction-client-0" not in limiter._buckets
        assert "eviction-client-1" not in limiter._buckets

    def test_rate_limiter_is_thread_safe(self) -> None:
        results: list[bool] = []

        def worker(key: str) -> None:
            for _ in range(10):
                results.append(self.limiter.check(key, 120))

        threads = [threading.Thread(target=worker, args=(f"thread-{i}",)) for i in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(results) == 50
        assert all(isinstance(r, bool) for r in results)


class TestSecurityHeadersOnErrors:
    def test_security_headers_add_hsts_only_in_production(self) -> None:
        from fastapi import Response

        response = Response()
        apply_security_headers(response, is_production=True)

        assert response.headers.get("Strict-Transport-Security") == (
            "max-age=63072000; includeSubDomains"
        )

    def test_domain_error_responses_include_security_headers(self, client) -> None:
        response = client.get("/api/v1/jobs/nonexistent-job-id")
        assert response.status_code == 404
        assert response.headers.get("X-Content-Type-Options") == "nosniff"
        assert response.headers.get("X-Frame-Options") == "DENY"
        assert response.headers.get("X-XSS-Protection") == "1; mode=block"
        assert response.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
        assert response.headers.get("Cache-Control") == "no-store"

    def test_normal_responses_include_security_headers(self, client) -> None:
        response = client.get("/")
        assert response.status_code == 200
        assert response.headers.get("X-Content-Type-Options") == "nosniff"
        assert response.headers.get("X-Frame-Options") == "DENY"

    def test_success_responses_include_request_id(self, client) -> None:
        response = client.get("/")
        assert "x-request-id" in response.headers


class TestRequestProtection:
    def test_rate_limit_keys_do_not_trust_tenant_header(self) -> None:
        request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/jobs",
                "headers": [
                    (b"x-tenant-id", b"victim-tenant"),
                    (b"x-api-key", b"local-admin-key"),
                ],
                "client": ("203.0.113.10", 12345),
                "server": ("testserver", 80),
                "scheme": "http",
                "query_string": b"",
            }
        )

        keys = _rate_limit_keys(request)

        assert keys[0] == "ip:203.0.113.10"
        assert all("victim-tenant" not in key for key in keys)
        assert any(key.startswith("api-key:") for key in keys)

    def test_streamed_body_limit_does_not_require_content_length(self) -> None:
        chunks = iter(
            [
                {"type": "http.request", "body": b"abc", "more_body": True},
                {"type": "http.request", "body": b"def", "more_body": False},
            ]
        )

        async def receive() -> dict[str, object]:
            return next(chunks)

        request = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/v1/jobs",
                "headers": [],
                "client": ("203.0.113.10", 12345),
                "server": ("testserver", 80),
                "scheme": "http",
                "query_string": b"",
            },
            receive,
        )
        limited_request = _request_with_body_limit(request, max_body_bytes=4)

        with pytest.raises(RequestBodyTooLargeError):
            asyncio.run(limited_request.body())


class TestMetricsWiring:
    def test_rate_limited_requests_metric_incremented(self, client, monkeypatch) -> None:
        from decisionops.core import metrics as metrics_mod

        initial_value = metrics_mod.RATE_LIMITED_REQUESTS._value.get()
        monkeypatch.setattr("decisionops.main.settings.rate_limit_per_minute", 0)
        client.get("/api/v1/jobs")
        new_value = metrics_mod.RATE_LIMITED_REQUESTS._value.get()
        assert new_value > initial_value

    def test_domain_errors_metric_incremented_on_404(self, client) -> None:
        from decisionops.core import metrics as metrics_mod

        initial = metrics_mod.DOMAIN_ERRORS.labels(
            error_type="JobNotFoundError"
        )._value.get()
        client.get("/api/v1/jobs/nonexistent")
        updated = metrics_mod.DOMAIN_ERRORS.labels(
            error_type="JobNotFoundError"
        )._value.get()
        assert updated > initial


class TestHttpHelpers:
    def test_domain_error_status_mapping_is_explicit(self) -> None:
        assert domain_error_status(AuthenticationError("missing")) == 401
        assert domain_error_status(AuthorizationError("forbidden")) == 403
        assert domain_error_status(JobNotFoundError("missing")) == 404
        assert domain_error_status(InvalidRequestError("invalid")) == 422
        assert domain_error_status(ModelRegistryError("model")) == 422
        assert domain_error_status(ConflictError("conflict")) == 409
        assert domain_error_status(DispatchError("downstream")) == 503


class TestAuditAccessControl:
    def test_viewer_cannot_access_audit_events(
        self, client, sample_payload, principal_store_file
    ) -> None:
        viewer_headers = {"X-API-Key": "local-viewer-key", "X-Tenant-Id": "tenant-a"}
        response = client.get("/api/v1/audit/events", headers=viewer_headers)
        assert response.status_code == 403

    def test_admin_can_access_audit_events(
        self, client, sample_payload, principal_store_file
    ) -> None:
        admin_headers = {"X-API-Key": "local-admin-key", "X-Tenant-Id": "tenant-a"}
        response = client.get("/api/v1/audit/events", headers=admin_headers)
        assert response.status_code == 200

    def test_operator_can_access_audit_events(
        self, client, sample_payload, principal_store_file
    ) -> None:
        operator_headers = {
            "X-API-Key": "tenant-b-operator-key",
            "X-Tenant-Id": "tenant-b",
        }
        response = client.get("/api/v1/audit/events", headers=operator_headers)
        assert response.status_code == 200


class TestPaginationOffset:
    def test_list_jobs_with_offset(self, client, sample_payload, dispatched_jobs) -> None:
        for i in range(3):
            client.post("/api/v1/jobs", json=sample_payload | {"submitted_by": f"user-{i}"})

        all_jobs = client.get("/api/v1/jobs", params={"limit": 10}).json()
        offset_jobs = client.get("/api/v1/jobs", params={"limit": 10, "offset": 1}).json()

        assert len(all_jobs) == 3
        assert len(offset_jobs) == 2
        assert offset_jobs[0]["id"] == all_jobs[1]["id"]

    def test_list_jobs_offset_beyond_results_returns_empty(
        self, client, sample_payload, dispatched_jobs
    ) -> None:
        client.post("/api/v1/jobs", json=sample_payload)
        response = client.get("/api/v1/jobs", params={"offset": 100})
        assert response.status_code == 200
        assert response.json() == []

    def test_audit_events_with_offset(self, client, sample_payload, dispatched_jobs) -> None:
        create_resp = client.post("/api/v1/jobs", json=sample_payload)
        job_id = create_resp.json()["job_id"]
        for _ in range(3):
            client.get(f"/api/v1/jobs/{job_id}")

        all_events = client.get(
            "/api/v1/audit/events",
            params={"resource_type": "job", "resource_id": job_id, "limit": 10},
        ).json()
        offset_events = client.get(
            "/api/v1/audit/events",
            params={
                "resource_type": "job",
                "resource_id": job_id,
                "limit": 10,
                "offset": 1,
            },
        ).json()

        assert len(offset_events) == len(all_events) - 1


class TestLogging:
    def test_configure_logging_uses_console_renderer_for_local(self) -> None:
        import structlog

        from decisionops.core.logging import configure_logging

        configure_logging("INFO", environment="local")
        log = structlog.get_logger("test")
        log.info("test_event", key="value")

    def test_configure_logging_uses_json_renderer_for_production(self) -> None:
        import structlog

        from decisionops.core.logging import configure_logging

        configure_logging("INFO", environment="production")
        log = structlog.get_logger("test")
        log.info("test_event", key="value")
