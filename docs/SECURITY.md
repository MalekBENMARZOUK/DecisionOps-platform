# Security

DecisionOps Platform is designed for multi-tenant operational workloads. The
default local configuration is convenient for demos; production deployments
should use managed secrets, private networking, TLS termination, and explicit
origin controls.

## Authentication

The API accepts API keys through `X-API-Key` and tenant context through
`X-Tenant-Id`. Keys are stored as salted PBKDF2-HMAC-SHA256 hashes in the
principal store.

Use `config/principals.example.json` only as a template. Replace all sample
keys before exposing the API.

## Authorization

Every principal has:

- `principal_id`
- `tenant_id`
- `roles`
- `allowed_model_keys`

Service methods receive a `PrincipalContext` and repository reads include tenant
scope. A job ID from another tenant should resolve as `404`, not as an
authorization leak.

## Secrets

Recommended production handling:

- Store principal JSON in a secret manager or orchestrator secret.
- Do not bake API keys into container images.
- Rotate keys by publishing a new principal store and restarting API workers.
- Keep `.env` out of version control.
- Restrict database and Redis network access to application services.

## Request Controls

The API includes request body limits, request timeout middleware, request IDs,
CORS configuration, and rate limiting backed by Redis.

Production settings to review:

| Setting | Recommendation |
|---|---|
| `AUTH_ENABLED` | `true` |
| `ALLOWED_ORIGINS` | Explicit trusted origins |
| `MAX_REQUEST_BODY_BYTES` | Keep near the smallest expected payload size |
| `RATE_LIMIT_PER_MINUTE` | Tune per tenant and workload |
| `REQUEST_TIMEOUT_SECONDS` | Lower than upstream gateway timeout |

## Audit Events

Audit events are tenant scoped and retained according to
`AUDIT_RETENTION_DAYS`. Admin and operator principals can query audit events.
Viewer principals cannot access audit history.

## Reporting

For demo repositories, open an issue with:

- affected endpoint or component
- expected and observed behavior
- reproduction steps
- relevant logs or request IDs
- whether any tenant data may have been exposed
