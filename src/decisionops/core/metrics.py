from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

HTTP_REQUESTS = Counter(
    "decisionops_http_requests_total",
    "Number of HTTP requests handled by the API.",
    ["method", "path", "status_code"],
)
HTTP_REQUEST_DURATION = Histogram(
    "decisionops_http_request_duration_seconds",
    "HTTP request duration in seconds.",
    ["method", "path"],
)
UNHANDLED_EXCEPTIONS = Counter(
    "decisionops_unhandled_exceptions_total",
    "Number of unexpected exceptions handled by the API.",
    ["exception_type"],
)
DOMAIN_ERRORS = Counter(
    "decisionops_domain_errors_total",
    "Number of domain-level errors by error type.",
    ["error_type"],
)
RATE_LIMITED_REQUESTS = Counter(
    "decisionops_rate_limited_requests_total",
    "Number of requests rejected due to rate limiting.",
)
AUTH_FAILURES = Counter(
    "decisionops_auth_failures_total",
    "Number of authentication failures.",
    ["reason"],
)
AUDIT_EVENT_RECORDINGS = Counter(
    "decisionops_audit_event_recordings_total",
    "Number of audit events attempted by outcome.",
    ["outcome"],
)

JOB_SUBMISSIONS = Counter(
    "decisionops_job_submissions_total",
    "Number of submitted optimization jobs.",
    ["model_key"],
)
JOB_COMPLETIONS = Counter(
    "decisionops_job_completions_total",
    "Number of completed optimization jobs by terminal status.",
    ["model_key", "status"],
)
JOB_CANCELLATIONS = Counter(
    "decisionops_job_cancellations_total",
    "Number of jobs cancelled by operators.",
    ["model_key"],
)
JOB_RETRIES = Counter(
    "decisionops_job_retries_total",
    "Number of run retries triggered by the worker.",
    ["model_key"],
)
JOB_DEAD_LETTERS = Counter(
    "decisionops_job_dead_letters_total",
    "Number of runs moved to dead-letter state after retries were exhausted.",
    ["model_key"],
)
JOB_QUEUE_LATENCY = Histogram(
    "decisionops_job_queue_latency_seconds",
    "Queue waiting time between job submission and execution start.",
    ["model_key"],
)
JOB_SOLVE_DURATION = Histogram(
    "decisionops_job_solve_duration_seconds",
    "Solver wall-clock duration.",
    ["model_key"],
)
IN_PROGRESS_RUNS = Gauge(
    "decisionops_in_progress_runs",
    "Current number of running optimization solves.",
    ["model_key"],
)
QUEUE_DEPTH = Gauge(
    "decisionops_queue_depth",
    "Number of queued or retrying runs visible to the API.",
    ["model_key"],
)
DB_POOL_SIZE = Gauge(
    "decisionops_db_pool_size",
    "Current size of the database connection pool.",
)
DB_POOL_CHECKED_OUT = Gauge(
    "decisionops_db_pool_checked_out",
    "Number of database connections currently checked out.",
)


def render_metrics() -> bytes:
    return generate_latest()


__all__ = [
    "AUDIT_EVENT_RECORDINGS",
    "AUTH_FAILURES",
    "CONTENT_TYPE_LATEST",
    "DB_POOL_CHECKED_OUT",
    "DB_POOL_SIZE",
    "DOMAIN_ERRORS",
    "HTTP_REQUESTS",
    "HTTP_REQUEST_DURATION",
    "IN_PROGRESS_RUNS",
    "JOB_CANCELLATIONS",
    "JOB_COMPLETIONS",
    "JOB_DEAD_LETTERS",
    "JOB_QUEUE_LATENCY",
    "JOB_RETRIES",
    "JOB_SOLVE_DURATION",
    "JOB_SUBMISSIONS",
    "QUEUE_DEPTH",
    "RATE_LIMITED_REQUESTS",
    "UNHANDLED_EXCEPTIONS",
    "render_metrics",
]
