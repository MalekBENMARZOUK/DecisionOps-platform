# Example Payloads

Ready-to-submit JSON payloads for the DecisionOps API.

## Usage

```bash
# Submit the charging scheduler example
curl -X POST http://localhost:8000/api/v1/jobs \
  -H "Content-Type: application/json" \
  -H "X-API-Key: local-admin-key" \
  -H "X-Tenant-Id: tenant-a" \
  -d @examples/payloads/charging_scheduler.json

# Submit the workforce planning example
curl -X POST http://localhost:8000/api/v1/jobs \
  -H "Content-Type: application/json" \
  -H "X-API-Key: local-admin-key" \
  -H "X-Tenant-Id: tenant-a" \
  -d @examples/payloads/workforce_planning.json
```

## Files

| File | Model | Description |
|---|---|---|
| `charging_scheduler.json` | `charging-scheduler` | 3-vehicle fleet charging over a 6-hour horizon |
| `workforce_planning.json` | `workforce-planning` | 5-day, 3-shift schedule for 5 workers |
