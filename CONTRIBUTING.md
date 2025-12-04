# Contributing

This project favors small, testable changes that keep optimization models
operationally predictable.

## Development Workflow

```bash
python -m pip install --upgrade pip
python -m pip install -e .[dev]
make lint
make test
```

Use Docker Compose when validating service wiring, migrations, Redis/Celery
behavior, dashboard connectivity, and Prometheus/Grafana configuration.

## Commit Style

Use concise conventional-style messages when practical:

- `feat:` user-visible functionality
- `fix:` bug fixes
- `refactor:` structure-preserving code changes
- `test:` test-only changes
- `docs:` documentation
- `chore:` maintenance
- `ci:` automation
- `release:` release preparation

## Adding A Model

1. Implement `OptimizationModel` in `src/decisionops/optimization/models/`.
2. Define Pydantic input and parameter models.
3. Return `OptimizationResult` with objective value, KPIs, decisions, diagnostics,
   solver name, solver version, and solution status.
4. Register the model in `decisionops.optimization.registry`.
5. Add example payloads under `examples/payloads`.
6. Add unit tests for validation, infeasible inputs, and successful solves.
7. Add integration coverage for API submission if the model changes request or
   response behavior.

## Testing Guidance

- Unit tests should avoid live PostgreSQL and Redis when a repository/session
  fixture is enough.
- Integration tests should assert tenant isolation, status mapping, and
  serialized API responses.
- Operational scripts should be import-safe and testable without requiring the
  full Compose stack.
- Solver tests should keep inputs small so CI remains fast and deterministic.

## Documentation

Update the relevant docs when behavior changes:

| Change | Documentation |
|---|---|
| Endpoint or schema | `docs/API_REFERENCE.md` |
| Runtime architecture | `docs/ARCHITECTURE.md` |
| Deployment or incident behavior | `docs/RUNBOOK.md` |
| Auth, tenancy, request controls | `docs/SECURITY.md` |
| User-facing release | `CHANGELOG.md` |
