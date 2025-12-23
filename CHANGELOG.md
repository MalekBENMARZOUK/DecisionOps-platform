# Changelog

All notable changes to DecisionOps Platform are documented here.

## 1.1.0 - 2025-12-18

### Added

- Tenant-scoped idempotency that includes model parameters.
- Rerun and replay workflows for operational recovery.
- Run comparison endpoint for objective and KPI deltas.
- Audit event listing with role-based access controls.
- Worker metrics endpoint and expanded Prometheus/Grafana coverage.
- Deployment checklist for promotion, runtime configuration, and rollback.
- Model onboarding guide for production-ready solver additions.

### Changed

- Hardened request middleware with request IDs, body limits, timeouts, and rate
  limiting.
- Improved worker diagnostics, retry metadata, queue latency, and dead-letter
  handling.
- Expanded API, service, repository, worker, migration, and model test coverage.

## 1.0.0 - 2025-09-25

### Added

- FastAPI job API for asynchronous optimization submissions.
- Celery worker execution path backed by Redis.
- PostgreSQL persistence with Alembic migrations.
- Charging scheduler and workforce planning OR-Tools models.
- Streamlit operator dashboard.
- Docker Compose stack with Prometheus, Grafana, and Alertmanager.

## 0.3.0 - 2025-07-10

### Added

- Multi-tenant principal store with API key hashing.
- Model registry and model descriptor endpoint.
- Repository tests and SQLite-backed service tests.

## 0.2.0 - 2025-04-24

### Added

- SQLAlchemy job and run schema.
- Initial solver contracts and reproducibility hash design.
- Local development Makefile and CI workflow.

## 0.1.0 - 2025-02-14

### Added

- Project scaffold, package metadata, and initial documentation.
