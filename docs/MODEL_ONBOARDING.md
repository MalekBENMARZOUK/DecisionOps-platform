# Model Onboarding

New optimization models should feel like product features, not isolated solver
scripts. A model is ready for the platform when it has a typed input schema,
validated parameters, deterministic outputs, tests, examples, and operator
diagnostics.

## Implementation Checklist

1. Create a module in `src/decisionops/optimization/models/`.
2. Define a Pydantic problem model for input validation.
3. Define a Pydantic parameter model with `extra="forbid"`.
4. Implement `OptimizationModel.solve`.
5. Return an `OptimizationResult` with solver name, solver version, solution
   status, objective value, KPIs, decisions, diagnostics, and warnings when
   applicable.
6. Register the model in `decisionops.optimization.registry`.
7. Add a representative JSON payload under `examples/payloads/`.
8. Add unit tests for valid solve, invalid payloads, and edge cases.
9. Add API coverage if the model introduces new request or response behavior.
10. Update documentation and the Postman collection when operators need a new
    workflow.

## Result Design

Model outputs should be stable enough for run comparison and replay:

| Field | Guidance |
|---|---|
| `objective_value` | Use the raw solver objective when available |
| `kpis` | Include business-facing scalar values suitable for comparison |
| `decisions` | Include the actual schedule, assignment, or allocation output |
| `diagnostics` | Include solver status codes, timing, variable counts, and parameter context |
| `warnings` | Use for feasible but operationally risky results |

Avoid embedding large binary artifacts in `result_payload`. Store only structured
JSON that clients and dashboards can render predictably.

## Reproducibility

The platform stores the validated input snapshot, parameters, model key, and
model version for each run. Update the model version when behavior changes in a
way that can alter objective values, decisions, or KPIs for the same input.

When model parameters change:

- keep defaults backwards compatible when possible
- reject unknown parameters with `extra="forbid"`
- document the operational effect of each parameter
- include parameter values in diagnostics for later investigation
