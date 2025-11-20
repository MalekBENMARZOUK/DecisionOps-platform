# Architecture

DecisionOps Platform turns optimization models into managed, observable jobs. The
runtime is split between a synchronous API layer, asynchronous Celery workers,
persistent run storage, and a monitoring/dashboard surface for operators.

## System Context

```text
Client / Dashboard
      |
      | REST + API key
      v
FastAPI API  ---- PostgreSQL
      |              ^
      | Celery task  |
      v              |
Redis broker ---- Celery workers
      |
      v
Prometheus / Grafana / Alertmanager
```

The API accepts validated model payloads, stores immutable input snapshots, and
queues solver runs. Workers execute the registered optimization model, persist
solver diagnostics and decisions, and update job status for clients and
operators.

## Core Packages

| Package | Responsibility |
|---|---|
| `decisionops.api` | FastAPI routers, dependency wiring, principal lookup, request handling |
| `decisionops.core` | Configuration, logging, metrics, errors, rate limiting, middleware |
| `decisionops.db` | SQLAlchemy models, sessions, repositories, Alembic migrations |
| `decisionops.optimization` | Model registry, base contracts, OR-Tools model implementations |
| `decisionops.services` | Job orchestration, audit recording, run comparison, authorization checks |
| `decisionops.worker` | Celery configuration, execution coordinator, retries, dead-letter handling |

## Job Lifecycle

1. A client submits `POST /api/v1/jobs` with a `model_key`, problem payload,
   optional parameters, tags, priority, idempotency key, and correlation ID.
2. The API authenticates the principal, checks tenant scope, validates access to
   the requested model, and validates the model-specific payload.
3. The service stores an `optimization_jobs` row and first `optimization_runs`
   row with a reproducibility hash built from model key, model version, input,
   and parameters.
4. The Celery dispatcher queues the run on the optimization queue.
5. A worker loads the persisted run, executes the registered model, records
   decisions, KPIs, solver diagnostics, queue latency, and solve duration.
6. The API exposes job/run state, reruns, replays, cancellations, comparisons,
   audit events, and Prometheus metrics.

## Data Model

`optimization_jobs` is the durable user-facing job record. It stores tenant
ownership, status, submission metadata, input hash, latest run summary, and
idempotency metadata.

`optimization_runs` is the execution history. Each job can have many attempts.
Runs store immutable input snapshots, validated parameters, solver metadata,
diagnostics, result payloads, retry counters, task IDs, cancellation fields, and
dead-letter timestamps.

`audit_events` records security-relevant actions for tenant-scoped inspection.

## Tenancy And Authorization

Every job, run, and audit event has a `tenant_id`. The API derives the principal
from `X-API-Key` and `X-Tenant-Id`, then passes that principal through the
service layer. Repository lookups include tenant filters so cross-tenant job
IDs resolve as not found.

Roles are intentionally small:

| Role | Capabilities |
|---|---|
| `admin` | Submit, inspect, rerun, replay, cancel, compare, audit |
| `operator` | Submit and operate jobs for allowed models |
| `viewer` | Inspect allowed models and existing tenant data |

Model access can be further restricted with `allowed_model_keys` per principal.

## Failure Handling

The platform distinguishes validation failures, authorization failures,
conflicts, dispatch failures, missing resources, and unexpected internal errors.
Service exceptions are mapped to stable HTTP status codes by the API error
handlers.

Workers record failed runs with solver diagnostics when possible. Retry behavior
is controlled by `DEFAULT_RUN_MAX_RETRIES` and `DEFAULT_RETRY_BACKOFF_SECONDS`.
Exhausted runs can be sent to the dead-letter queue for operator review.

## Observability

The API and worker expose Prometheus metrics for submissions, completions, queue
depth, retries, dead letters, queue latency, solve duration, in-progress runs,
HTTP requests, and audit recording outcomes. Grafana dashboards and alert rules
are shipped under `monitoring/`.

Structured logs include request IDs and operational event names so API, worker,
and dashboard activity can be correlated during incident response.
