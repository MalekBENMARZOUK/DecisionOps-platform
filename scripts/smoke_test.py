from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from urllib import error, request

DEFAULT_SMOKE_PAYLOAD = {
    "model_key": "charging-scheduler",
    "submitted_by": "smoke-test",
    "priority": 3,
    "tags": ["smoke-test"],
    "parameters": {
        "late_delivery_penalty": 250.0,
        "minimum_energy_penalty": 500.0,
        "timeout_seconds": 120,
    },
    "problem": {
        "horizon_slots": 6,
        "slot_minutes": 60,
        "site_capacity_kw": [80, 80, 60, 60, 40, 40],
        "price_per_kwh": [0.18, 0.16, 0.15, 0.20, 0.29, 0.35],
        "vehicles": [
            {
                "vehicle_id": "veh-001",
                "arrival_slot": 0,
                "departure_slot": 4,
                "required_energy_kwh": 110,
                "minimum_energy_kwh": 70,
                "max_power_kw": 40,
                "priority_weight": 1.5,
            },
            {
                "vehicle_id": "veh-002",
                "arrival_slot": 1,
                "departure_slot": 6,
                "required_energy_kwh": 90,
                "minimum_energy_kwh": 60,
                "max_power_kw": 30,
                "priority_weight": 1.0,
            },
        ],
    },
}


def build_headers(api_key: str | None, tenant_id: str | None) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    if tenant_id:
        headers["X-Tenant-Id"] = tenant_id
    return headers


def call_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, object] | None = None,
) -> tuple[int, dict[str, object]]:
    encoded = None
    request_headers = dict(headers or {})
    if payload is not None:
        encoded = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"

    http_request = request.Request(url, data=encoded, headers=request_headers, method=method)
    with request.urlopen(http_request, timeout=10) as response:
        body = response.read().decode("utf-8")
        return response.status, json.loads(body) if body else {}


def call_text(url: str, *, headers: dict[str, str] | None = None) -> tuple[int, str]:
    http_request = request.Request(url, headers=headers or {}, method="GET")
    with request.urlopen(http_request, timeout=10) as response:
        return response.status, response.read().decode("utf-8")


def wait_for_ready(base_url: str, timeout_seconds: int) -> None:
    ready_url = f"{base_url}/api/v1/health/ready"
    deadline = time.time() + timeout_seconds
    last_error = "service never became ready"
    while time.time() < deadline:
        try:
            status, payload = call_json(ready_url)
            if status == 200 and payload.get("status") == "ready":
                print("READY  /api/v1/health/ready")
                return
            last_error = f"unexpected readiness payload: {payload}"
        except Exception as exc:
            last_error = str(exc)
        time.sleep(2)
    raise RuntimeError(f"Readiness check failed: {last_error}")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def load_payload(payload_file: str | None) -> dict[str, object]:
    if payload_file:
        return json.loads(Path(payload_file).read_text(encoding="utf-8"))
    return DEFAULT_SMOKE_PAYLOAD


def main() -> int:
    parser = argparse.ArgumentParser(description="DecisionOps local bring-up smoke test")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument("--api-key", default=os.getenv("DASHBOARD_API_KEY", "local-admin-key"))
    parser.add_argument("--tenant-id", default=os.getenv("DASHBOARD_TENANT_ID", "tenant-a"))
    parser.add_argument(
        "--payload-file",
        default=None,
    )
    parser.add_argument(
        "--skip-submit",
        action="store_true",
        help="Skip demo job submission and only verify service surfaces.",
    )
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    auth_headers = build_headers(args.api_key, args.tenant_id)

    try:
        wait_for_ready(base_url, args.timeout)

        status, root_payload = call_json(f"{base_url}/")
        require(status == 200, "Root endpoint did not return 200")
        require(root_payload.get("metrics") == "/metrics", "Root endpoint missing metrics link")
        print("OK     /")

        status, live_payload = call_json(f"{base_url}/api/v1/health/live")
        require(status == 200 and live_payload.get("status") == "ok", "Live health check failed")
        print("OK     /api/v1/health/live")

        status, models_payload = call_json(f"{base_url}/api/v1/models", headers=auth_headers)
        require(status == 200, "Model registry endpoint did not return 200")
        require(isinstance(models_payload, list) and len(models_payload) >= 1, "No models exposed")
        print("OK     /api/v1/models")

        status, metrics_payload = call_text(f"{base_url}/metrics")
        require(status == 200, "Metrics endpoint did not return 200")
        for metric_name in (
            "decisionops_job_submissions_total",
            "decisionops_job_completions_total",
            "decisionops_queue_depth",
            "decisionops_in_progress_runs",
        ):
            require(metric_name in metrics_payload, f"Missing metric family: {metric_name}")
        print("OK     /metrics")

        if not args.skip_submit:
            payload = load_payload(args.payload_file)
            status, submit_payload = call_json(
                f"{base_url}/api/v1/jobs",
                method="POST",
                headers=auth_headers,
                payload=payload,
            )
            require(status == 202, "Job submission did not return 202")
            require(
                "job_id" in submit_payload and "run_id" in submit_payload,
                "Job submission payload incomplete",
            )
            print("OK     POST /api/v1/jobs")

    except error.HTTPError as exc:
        print(f"FAIL   {exc.code} {exc.reason}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"FAIL   {exc}", file=sys.stderr)
        return 1

    print("Smoke test completed successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())