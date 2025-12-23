# DecisionOps Platform

[![CI](https://github.com/MalekBENMARZOUK/DecisionOps_platform/actions/workflows/ci.yml/badge.svg)](https://github.com/MalekBENMARZOUK/DecisionOps_platform/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Code style: Ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://docs.astral.sh/ruff/)

This project is a backend for running optimization models as managed jobs instead of one-off scripts.

It exposes optimization models through a multi-tenant REST API, executes them asynchronously with Celery workers, stores jobs and runs in PostgreSQL, uses Redis for queueing and rate limiting, and provides operational visibility through Prometheus, Grafana, Alertmanager, and a Streamlit dashboard.

It currently includes two OR-Tools models:

- `charging-scheduler`: fleet EV charging optimization with a linear programming solver (`GLOP`)
- `workforce-planning`: workforce shift scheduling with a constraint programming solver (`CP-SAT`)

### Tech Stack

- Python 3.11
- FastAPI
- Google OR-Tools
- Celery + Redis
- PostgreSQL + SQLAlchemy + Alembic
- Streamlit
- Prometheus + Grafana + Alertmanager
- Ruff, mypy, pytest
- Docker Compose

## Key Features

- Multi-tenant optimization API with API-key authentication and role-based access
- Managed job lifecycle: submit, track, cancel, rerun, replay, compare
- Registry-based model architecture for adding new solvers without changing API design
- Tenant-scoped idempotency, including model parameters, to safely handle duplicate submissions
- Persistent run metadata, KPIs, solver diagnostics, and decision payloads
- Streamlit operator dashboard for visibility into jobs and runs
- Built-in observability stack with API metrics, worker metrics, dashboards, and alert rules
- Security controls including request size limits, timeout handling, request IDs, and rate limiting

## Documentation

| Document | Purpose |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | System design, runtime lifecycle, data model, tenancy, observability |
| [API Reference](docs/API_REFERENCE.md) | Endpoint guide, request examples, status codes, auth headers |
| [Operations Runbook](docs/RUNBOOK.md) | Local startup, release checks, migrations, incident response |
| [Deployment](docs/DEPLOYMENT.md) | Promotion flow, runtime configuration, rollback guidance |
| [Model Onboarding](docs/MODEL_ONBOARDING.md) | Checklist for adding production-ready optimization models |
| [Security](docs/SECURITY.md) | Auth model, tenant isolation, secrets, request controls |
| [Contributing](CONTRIBUTING.md) | Development workflow, commit style, model contribution checklist |
| [Changelog](CHANGELOG.md) | Release history and notable changes |

## Setup

### Docker Compose


```bash
git clone https://github.com/MalekBENMARZOUK/DecisionOps_platform.git
cd DecisionOps_platform
cp .env.example .env
docker compose up --build
```

Services exposed locally:

| Service | URL | Credentials |
|---|---|---|
| API docs (Swagger) | http://localhost:8000/docs | API key (see below) |
| Streamlit dashboard | http://localhost:8501 | n/a |
| Prometheus | http://localhost:9090 | n/a |
| Grafana | http://localhost:3000 | `admin` / `admin` |
| Alertmanager | http://localhost:9093 | n/a |

Docker Compose services :

| Service | Description |
|---|---|
| `postgres` | PostgreSQL 16 database |
| `redis` | Redis 7 for Celery broker and rate limiting |
| `migrate` | Runs Alembic migrations on startup |
| `api` | FastAPI application server |
| `worker` | Celery worker (optimization queue, concurrency 4, Prometheus metrics on port 9108) |
| `worker-dlq` | Dead-letter queue worker (concurrency 1, Prometheus metrics on port 9108) |
| `worker-beat` | Celery Beat scheduler |
| `dashboard` | Streamlit operator dashboard |
| `prometheus` | Prometheus metrics collection |
| `alertmanager` | Alertmanager for alert routing |
| `grafana` | Grafana dashboards |
| `postgres-exporter` | Prometheus exporter for PostgreSQL |
| `redis-exporter` | Prometheus exporter for Redis |

### Local Python workflow

Prerequisites:

- Python 3.11+
- PostgreSQL
- Redis

```bash
make install
alembic upgrade head
make run-api
make run-worker
make run-dashboard
```

### Makefile targets

| Target | Description |
|---|---|
| `make install` | Install project in editable mode with dev dependencies |
| `make lint` | Run Ruff linting and mypy type checking |
| `make test` | Run tests with coverage report |
| `make run-api` | Start the API server with hot-reload |
| `make run-worker` | Start the Celery optimization worker |
| `make run-dashboard` | Start the Streamlit operator dashboard |
| `make migrate` | Apply database migrations |
| `make verify-migrations` | Verify migrations against a live database |
| `make load-test` | Run load test against a running stack |

### Validation commands

```bash
make lint
make test
python scripts/smoke_test.py
python scripts/verify_migrations.py
```

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `APP_NAME` | `DecisionOps Platform` | Application display name |
| `ENVIRONMENT` | `local` | Deployment environment (`local`, `staging`, `production`) |
| `LOG_LEVEL` | `INFO` | Logging level |
| `DATABASE_URL` | `postgresql+psycopg://...` | PostgreSQL connection string |
| `DB_POOL_SIZE` | `10` | SQLAlchemy connection pool size |
| `DB_MAX_OVERFLOW` | `20` | Max overflow connections beyond pool |
| `DB_POOL_TIMEOUT_SECONDS` | `30` | Seconds to wait for a pool connection |
| `DB_STATEMENT_TIMEOUT_MS` | `30000` | Per-statement SQL timeout (ms) |
| `REDIS_URL` | `redis://redis:6379/0` | Redis connection string |
| `CELERY_TASK_ALWAYS_EAGER` | `false` | Run Celery tasks synchronously (for testing) |
| `DEFAULT_QUEUE` | `optimization` | Default Celery queue name |
| `AUTH_ENABLED` | `true` | Enable API-key authentication |
| `PRINCIPAL_STORE_FILE` | n/a | Path to the principals JSON file |
| `PRINCIPAL_STORE_JSON` | n/a | Inline JSON string of principals (alternative to file) |
| `ALLOWED_ORIGINS` | `["http://localhost:8501"]` | CORS allowed origins |
| `RATE_LIMIT_PER_MINUTE` | `120` | Max requests per minute per client IP and API key |
| `MAX_REQUEST_BODY_BYTES` | `1048576` | Request body size limit (bytes) |
| `REQUEST_TIMEOUT_SECONDS` | `60` | HTTP request timeout |
| `GRACEFUL_SHUTDOWN_TIMEOUT_SECONDS` | `30` | Graceful shutdown window |
| `MAX_LIST_LIMIT` | `100` | Maximum items returned in list endpoints |
| `REQUIRE_WORKER_READY_CHECK` | `false` | Gate readiness on Celery worker availability |
| `WORKER_METRICS_ENABLED` | `true` | Start a Prometheus metrics endpoint in Celery worker containers |
| `WORKER_METRICS_PORT` | `9108` | Port used by the worker metrics endpoint |
| `DEFAULT_RUN_TIMEOUT_SECONDS` | `900` | Default solver timeout per run |
| `MAX_RUN_TIMEOUT_SECONDS` | `3600` | Maximum allowed solver timeout |
| `DEFAULT_RUN_MAX_RETRIES` | `3` | Default retry count on transient solver failures |
| `DEFAULT_RETRY_BACKOFF_SECONDS` | `15` | Backoff between retries |
| `AUDIT_RETENTION_DAYS` | `365` | Days to retain audit events |
| `DASHBOARD_API_URL` | `http://api:8000` | API URL used by the Streamlit dashboard |
| `DASHBOARD_API_KEY` | n/a | API key used by the dashboard |
| `DASHBOARD_TENANT_ID` | n/a | Tenant ID used by the dashboard |


## Future Improvements

- Add OpenTelemetry tracing and richer failure correlation across API and workers
- Add a stronger operator UI for drill-down into run diagnostics and audit history

## Authentication

The API uses API-key authentication. Each principal is defined in a JSON file (or inline JSON) with:

- `principal_id` - unique identifier
- `tenant_id` - tenant scope for multi-tenancy
- `api_key_hash` - salted PBKDF2-HMAC-SHA256 hash of the API key
- `roles` - `admin`, `operator`, or `viewer`
- `allowed_model_keys` - restrict which models a principal can submit to (empty = all)

See [`config/principals.example.json`](config/principals.example.json) for the shipped example principals. Pass the API key in the `X-API-Key` header and tenant in `X-Tenant-Id`.

## License

This project is licensed under the [MIT License](LICENSE).
