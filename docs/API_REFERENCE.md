# API Reference

The API is served under `/api/v1`. In local Docker Compose, interactive OpenAPI
docs are available at `http://localhost:8000/docs`.

## Authentication

Production-like environments use API-key authentication:

```http
X-API-Key: local-admin-key
X-Tenant-Id: tenant-a
```

Principals are loaded from `PRINCIPAL_STORE_FILE` or `PRINCIPAL_STORE_JSON`.
Each principal includes a tenant, roles, a PBKDF2-HMAC-SHA256 API key hash, and
optional model allow-list.

## Health

| Method | Path | Description |
|---|---|---|
| `GET` | `/health/live` | Process liveness |
| `GET` | `/health/ready` | Database, Redis, and optional worker readiness |

## Models

| Method | Path | Description |
|---|---|---|
| `GET` | `/models` | List models visible to the authenticated principal |

The response includes model key, display name, version, description, and input
schema.

## Jobs

### Submit A Job

```http
POST /api/v1/jobs
Content-Type: application/json
```

```json
{
  "model_key": "charging-scheduler",
  "submitted_by": "ops@example.com",
  "priority": 4,
  "tags": ["demo", "fleet"],
  "idempotency_key": "fleet-2025-12-18-run-1",
  "correlation_id": "ticket-1234",
  "parameters": {
    "late_delivery_penalty": 250,
    "timeout_seconds": 300
  },
  "problem": {
    "horizon_slots": 4,
    "slot_minutes": 60,
    "site_capacity_kw": [60, 60, 50, 40],
    "price_per_kwh": [0.2, 0.18, 0.15, 0.25],
    "vehicles": [
      {
        "vehicle_id": "veh-01",
        "arrival_slot": 0,
        "departure_slot": 3,
        "required_energy_kwh": 70,
        "minimum_energy_kwh": 50,
        "max_power_kw": 30,
        "priority_weight": 1
      }
    ]
  }
}
```

Successful submissions return `202 Accepted` with job ID, run ID, model key,
status, and queue time.

### Inspect Jobs And Runs

| Method | Path | Description |
|---|---|---|
| `GET` | `/jobs` | List tenant jobs, optionally filtered by `status` and `model_key` |
| `GET` | `/jobs/{job_id}` | Fetch one job |
| `GET` | `/jobs/{job_id}/runs` | List execution attempts for a job |
| `GET` | `/runs/{run_id}` | Fetch one run |

Pagination uses `limit` and `offset`. The configured `MAX_LIST_LIMIT` caps
client-supplied limits.

### Operate Jobs

| Method | Path | Description |
|---|---|---|
| `POST` | `/jobs/{job_id}/cancel` | Mark active runs as cancelling and revoke Celery task IDs |
| `POST` | `/jobs/{job_id}/rerun` | Queue a new attempt using the original job payload |
| `POST` | `/runs/{run_id}/replay` | Queue a new attempt from a specific run snapshot |
| `POST` | `/runs/compare` | Compare objective and KPI deltas across runs of the same model |

Reruns accept new parameters. Replays merge source run parameters with supplied
overrides, preserving the original input snapshot for reproducibility.

## Audit

| Method | Path | Description |
|---|---|---|
| `GET` | `/audit/events` | List tenant audit events for admin/operator principals |

Filters: `resource_type`, `resource_id`, `limit`, and `offset`.

## Common Status Codes

| Status | Meaning |
|---|---|
| `202` | Job/run accepted for asynchronous execution |
| `400` | Malformed request metadata, such as invalid `Content-Length` |
| `401` | Missing or invalid API key |
| `403` | Principal lacks role or model access |
| `404` | Tenant-scoped job/run not found |
| `409` | Idempotency key conflict or concurrent write conflict |
| `413` | Request body exceeds configured size limit |
| `422` | Schema, model, or parameter validation failed |
| `503` | Dependency, queue, or worker readiness problem |
