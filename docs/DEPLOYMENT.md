# Deployment

DecisionOps Platform is packaged for containerized deployments. The included
Docker Compose stack is suitable for demos, local acceptance testing, and
single-host validation before moving the same service boundaries into a managed
runtime.

## Release Inputs

Before promoting a build, confirm:

- the image was built from a tagged commit
- database migrations were reviewed and tested
- `AUTH_ENABLED=true`
- API keys are supplied through a secret store
- PostgreSQL and Redis are reachable only from trusted application networks
- dashboard credentials and Grafana admin credentials have been rotated
- Prometheus alert receivers point to the correct operations channel

## Promotion Flow

1. Build the API/worker/dashboard image from the release commit.
2. Run `make lint`, `make test`, and `python scripts/verify_migrations.py`.
3. Apply migrations with `alembic upgrade head`.
4. Start API instances and check `/api/v1/health/ready`.
5. Start workers on the `optimization` and `optimization-dead-letter` queues.
6. Submit a smoke-test job with a known payload.
7. Confirm Prometheus metrics, Grafana dashboards, and alert rules are loading.
8. Open the Streamlit dashboard and verify it can list jobs for the configured
   tenant.

## Runtime Configuration

The following values should vary by environment:

| Setting | Local | Staging / Production |
|---|---|---|
| `ENVIRONMENT` | `local` | `staging` or `production` |
| `DATABASE_URL` | Compose PostgreSQL | Managed PostgreSQL |
| `REDIS_URL` | Compose Redis | Managed Redis or HA Redis |
| `PRINCIPAL_STORE_FILE` | Compose secret | Secret manager volume/file |
| `ALLOWED_ORIGINS` | Dashboard localhost | Explicit hosted dashboard origin |
| `REQUIRE_WORKER_READY_CHECK` | Optional | Enabled when readiness should gate traffic |

## Rollback

Rollback should keep data compatibility in mind:

1. Stop new traffic to the API.
2. Pause workers or drain the queue when the rollback is related to execution.
3. Confirm whether the previous image can read the current database schema.
4. Roll back application images before considering migration downgrade.
5. Prefer a forward fix for database changes unless a tested downgrade exists.

Historical runs are immutable, so failed or partially affected jobs should be
recovered through rerun or replay after the platform is stable.
