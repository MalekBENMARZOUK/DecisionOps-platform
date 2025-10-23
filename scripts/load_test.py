from __future__ import annotations

import argparse
import copy
import json
import os
import statistics
import sys
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib import error as urllib_error
from urllib import request as urllib_request

SmokeTestSupport = tuple[
    dict[str, Any],
    Callable[[str | None, str | None], dict[str, str]],
]


def load_smoke_test_support() -> SmokeTestSupport:
    try:
        from smoke_test import DEFAULT_SMOKE_PAYLOAD, build_headers
    except ModuleNotFoundError:
        script_dir = Path(__file__).resolve().parent
        if str(script_dir) not in sys.path:
            sys.path.insert(0, str(script_dir))
        from smoke_test import DEFAULT_SMOKE_PAYLOAD, build_headers

    return DEFAULT_SMOKE_PAYLOAD, build_headers


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    if len(values) == 1:
        return values[0]
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    lower_index = int(position)
    upper_index = min(lower_index + 1, len(ordered) - 1)
    fraction = position - lower_index
    return ordered[lower_index] + (ordered[upper_index] - ordered[lower_index]) * fraction


def write_summary(path: Path, summary: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")


def build_payload(
    *,
    base_payload: dict[str, Any],
    request_index: int,
    idempotency_mode: str,
    shared_idempotency_key: str,
) -> dict[str, Any]:
    payload = copy.deepcopy(base_payload)
    if idempotency_mode == "fixed":
        payload["idempotency_key"] = shared_idempotency_key
    elif idempotency_mode == "unique":
        payload["idempotency_key"] = f"{shared_idempotency_key}-{request_index}"
    else:
        payload.pop("idempotency_key", None)
    payload["submitted_by"] = f"load-test-{request_index}"
    return payload


def submit_job(
    *,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_seconds: int,
) -> dict[str, Any]:
    started_at = time.perf_counter()
    try:
        encoded = json.dumps(payload).encode("utf-8")
        request_headers = dict(headers)
        request_headers["Content-Type"] = "application/json"
        http_request = urllib_request.Request(
            url, data=encoded, headers=request_headers, method="POST"
        )
        with urllib_request.urlopen(http_request, timeout=timeout_seconds) as response:
            elapsed_ms = (time.perf_counter() - started_at) * 1000
            body_text = response.read().decode("utf-8")
            try:
                body = json.loads(body_text)
            except ValueError:
                body = {"raw": body_text}
            return {
                "status_code": response.status,
                "elapsed_ms": elapsed_ms,
                "body": body,
                "error": None,
            }
    except urllib_error.HTTPError as exc:
        elapsed_ms = (time.perf_counter() - started_at) * 1000
        try:
            body_text = exc.read().decode("utf-8")
            body = json.loads(body_text)
        except (ValueError, OSError):
            body = {}
        return {
            "status_code": exc.code,
            "elapsed_ms": elapsed_ms,
            "body": body,
            "error": None,
        }
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - started_at) * 1000
        return {
            "status_code": 0,
            "elapsed_ms": elapsed_ms,
            "body": {},
            "error": str(exc),
        }


def validate_args(*, request_count: int, concurrency: int, timeout_seconds: int) -> None:
    if request_count < 1:
        raise ValueError("--requests must be at least 1")
    if concurrency < 1:
        raise ValueError("--concurrency must be at least 1")
    if timeout_seconds < 1:
        raise ValueError("--timeout must be at least 1")


def build_summary(
    *,
    request_count: int,
    concurrency: int,
    idempotency_mode: str,
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    latencies = [float(result["elapsed_ms"]) for result in results]
    status_counts = Counter(int(result["status_code"]) for result in results)
    transport_errors = [
        str(result["error"])
        for result in results
        if result.get("error")
    ]
    job_ids = {
        result["body"].get("job_id")
        for result in results
        if isinstance(result["body"], dict) and result["body"].get("job_id")
    }
    return {
        "requests": request_count,
        "concurrency": concurrency,
        "idempotency_mode": idempotency_mode,
        "status_counts": dict(sorted(status_counts.items())),
        "latency_ms": {
            "p50": round(statistics.median(latencies), 2) if latencies else 0.0,
            "p95": round(percentile(latencies, 0.95), 2),
        },
        "distinct_job_ids": len(job_ids),
        "job_ids": sorted(job_id for job_id in job_ids if job_id is not None),
        "transport_error_count": len(transport_errors),
        "transport_errors": transport_errors,
        "successful_responses": status_counts.get(202, 0),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="DecisionOps concurrent submission load test")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--requests", type=int, default=20)
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--timeout", type=int, default=15)
    parser.add_argument(
        "--idempotency-mode",
        choices=["fixed", "unique", "none"],
        default="fixed",
    )
    parser.add_argument("--shared-idempotency-key", default="load-test-fixed-key")
    parser.add_argument("--api-key", default=os.getenv("DASHBOARD_API_KEY", "local-admin-key"))
    parser.add_argument("--tenant-id", default=os.getenv("DASHBOARD_TENANT_ID", "tenant-a"))
    parser.add_argument("--summary-file", type=Path, default=None)
    args = parser.parse_args()
    validate_args(
        request_count=args.requests,
        concurrency=args.concurrency,
        timeout_seconds=args.timeout,
    )

    default_smoke_payload, build_headers = load_smoke_test_support()
    submit_url = f"{args.base_url.rstrip('/')}/api/v1/jobs"
    headers = build_headers(args.api_key, args.tenant_id)
    payloads = [
        build_payload(
            base_payload=default_smoke_payload,
            request_index=index,
            idempotency_mode=args.idempotency_mode,
            shared_idempotency_key=args.shared_idempotency_key,
        )
        for index in range(args.requests)
    ]

    with ThreadPoolExecutor(max_workers=args.concurrency) as executor:
        results = list(
            executor.map(
                lambda payload: submit_job(
                    url=submit_url,
                    headers=headers,
                    payload=payload,
                    timeout_seconds=args.timeout,
                ),
                payloads,
            )
        )

    summary = build_summary(
        request_count=args.requests,
        concurrency=args.concurrency,
        idempotency_mode=args.idempotency_mode,
        results=results,
    )

    if args.summary_file is not None:
        write_summary(args.summary_file, summary)

    print(f"Requests: {args.requests}")
    print(f"Concurrency: {args.concurrency}")
    print(f"Status counts: {summary['status_counts']}")
    print(f"Latency p50: {summary['latency_ms']['p50']:.2f} ms")
    print(f"Latency p95: {summary['latency_ms']['p95']:.2f} ms")
    print(f"Distinct job ids: {summary['distinct_job_ids']}")
    if summary["transport_error_count"]:
        print(f"Transport errors: {summary['transport_error_count']}")

    if summary["transport_error_count"]:
        print("Observed transport errors during load test.")
        return 1
    if summary["successful_responses"] != args.requests:
        print("Expected every submission request to return HTTP 202.")
        return 1
    if args.idempotency_mode == "fixed" and summary["distinct_job_ids"] != 1:
        print("Expected exactly one distinct job id in fixed idempotency mode.")
        return 1
    if args.idempotency_mode == "unique" and summary["distinct_job_ids"] != args.requests:
        print("Expected one distinct job id per request in unique idempotency mode.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())