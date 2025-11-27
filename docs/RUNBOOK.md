# Operations Runbook

This runbook covers local operations, common checks, and recovery actions for
DecisionOps Platform.

## Local Startup

```bash
cp .env.example .env
docker compose up --build
```

Expected endpoints:

| Service | URL |
|---|---|
| API docs | `http://localhost:8000/docs` |
| API metrics | `http://localhost:8000/metrics` |
| Dashboard | `http://localhost:8501` |
| Prometheus | `http://localhost:9090` |
| Grafana | `http://localhost:3000` |
| Alertmanager | `http://localhost:9093` |

## Pre-Release Checks

Run these from the repository root:

```bash
make lint
make test
python scripts/smoke_test.py
python scripts/verify_migrations.py
```

For Compose deployments, verify the API and worker containers are healthy:

```bash
docker compose ps
docker compose logs api worker --tail=100
```

## Database Migrations

Migrations live in `alembic/versions`. The Compose `migrate` service runs
`alembic upgrade head` before API and worker startup.

Manual migration:

```bash
alembic upgrade head
python scripts/verify_migrations.py
```

Rollback should be planned per migration. Do not downgrade production data
without validating data preservation and application compatibility.

## Incident Checks

### API Not Ready

1. Call `GET /api/v1/health/live` to confirm the process is running.
2. Call `GET /api/v1/health/ready` to check database, Redis, and optional worker
   readiness.
3. Inspect `DATABASE_URL`, `REDIS_URL`, and migration logs.
4. Confirm PostgreSQL and Redis health checks are passing.

### Jobs Stuck In Queued

1. Check worker logs and Celery queue connectivity.
2. Inspect Prometheus `decisionops_queue_depth`.
3. Confirm `DEFAULT_QUEUE` matches the worker queue.
4. Restart workers if they lost broker connectivity.
5. Use rerun/replay rather than mutating historical run payloads.

### Solver Failures

1. Fetch the run with `GET /api/v1/runs/{run_id}`.
2. Inspect `diagnostics`, `error_message`, `solver_status`, and parameters.
3. Validate the submitted payload against `/api/v1/models` schema.
4. Replay with reduced constraints or adjusted penalties when appropriate.

### Dead-Letter Activity

1. Review `decisionops_job_dead_letters_total`.
2. Inspect worker and dead-letter worker logs.
3. Confirm retry settings are aligned with solver runtime and queue SLA.
4. Replay affected runs after resolving dependency or payload issues.

## Observability

Important metrics:

| Metric | Use |
|---|---|
| `decisionops_job_submissions_total` | Submission volume by model |
| `decisionops_job_completions_total` | Success/failure trend |
| `decisionops_queue_depth` | Backlog by model |
| `decisionops_in_progress_runs` | Active worker load |
| `decisionops_job_solve_duration_seconds` | Solver runtime distribution |
| `decisionops_job_queue_latency_seconds` | Queue delay and worker availability |
| `decisionops_job_dead_letters_total` | Exhausted retries |

Grafana dashboards are provisioned automatically from `monitoring/grafana/`.

## Safe Operating Rules

- Treat run input snapshots and result payloads as immutable audit records.
- Prefer rerun/replay for operational recovery.
- Keep production `AUTH_ENABLED=true`.
- Use explicit CORS origins outside local development.
- Rotate API keys by updating the principal store and redeploying the API.
- Increase solver timeouts only after checking queue latency and worker capacity.
