from __future__ import annotations

import json
import os
from typing import Any

import pandas as pd
import plotly.express as px
import requests
import streamlit as st

API_URL = os.getenv("DASHBOARD_API_URL", "http://localhost:8000")
API_PREFIX = "/api/v1"
DASHBOARD_API_KEY = os.getenv("DASHBOARD_API_KEY", "")
DASHBOARD_TENANT_ID = os.getenv("DASHBOARD_TENANT_ID", "default")


def request_headers() -> dict[str, str]:
    headers = {"X-Tenant-Id": DASHBOARD_TENANT_ID}
    if DASHBOARD_API_KEY:
        headers["X-API-Key"] = DASHBOARD_API_KEY
    return headers


def fetch_json(path: str, *, method: str = "GET", payload: dict[str, Any] | None = None) -> Any:
    url = f"{API_URL}{API_PREFIX}{path}"
    response = requests.request(
        method=method,
        url=url,
        json=payload,
        headers=request_headers(),
        timeout=10,
    )
    response.raise_for_status()
    return response.json()


st.set_page_config(page_title="DecisionOps Monitor", page_icon="D", layout="wide")
st.title("DecisionOps Monitor")
st.caption("Operational view across optimization jobs, runs, and comparative KPIs.")

try:
    jobs = fetch_json("/jobs?limit=20")
    models = fetch_json("/models")
    audit_events = fetch_json("/audit/events?limit=20")
except requests.RequestException as exc:
    st.error(f"Unable to reach the API: {exc}")
    st.stop()

job_frame = pd.DataFrame(jobs)
model_frame = pd.DataFrame(models)
audit_frame = pd.DataFrame(audit_events)

st.sidebar.header("Scope")
model_filter = st.sidebar.selectbox(
    "Model filter",
    options=["all"]
    + (
        sorted(job_frame["model_key"].dropna().unique().tolist())
        if not job_frame.empty
        else []
    ),
)
if model_filter != "all" and not job_frame.empty:
    job_frame = job_frame[job_frame["model_key"] == model_filter]

left, right, extra = st.columns(3)
left.metric("Registered Models", len(model_frame.index))
right.metric("Recent Jobs", len(job_frame.index))
extra.metric(
    "Succeeded Jobs",
    int((job_frame["status"] == "succeeded").sum()) if not job_frame.empty else 0,
)

st.subheader("Recent Job History")
if job_frame.empty:
    st.info("No jobs have been submitted yet.")
else:
    st.dataframe(
        job_frame[
            [
                "tenant_id",
                "id",
                "model_key",
                "status",
                "submitted_by",
                "priority",
                "latest_objective_value",
                "created_at",
                "completed_at",
            ]
        ],
        use_container_width=True,
        hide_index=True,
    )
    status_counts = job_frame["status"].value_counts().reset_index()
    status_counts.columns = ["status", "count"]
    st.plotly_chart(
        px.bar(status_counts, x="status", y="count", title="Job Status Distribution"),
        use_container_width=True,
    )

st.subheader("Run Inspection")
selected_job = st.selectbox(
    "Select a job",
    options=job_frame["id"].tolist() if not job_frame.empty else [],
)
if selected_job:
    runs = fetch_json(f"/jobs/{selected_job}/runs")
    run_frame = pd.DataFrame(runs)
    st.dataframe(run_frame, use_container_width=True, hide_index=True)

    if not run_frame.empty:
        latest_run = run_frame.iloc[0].to_dict()
        st.markdown("### Latest Run KPIs")
        kpis = latest_run.get("kpis", {})
        if kpis:
            kpi_columns = st.columns(min(len(kpis), 4))
            for column, item in zip(kpi_columns, kpis.items(), strict=False):
                name, value = item
                column.metric(name.replace("_", " ").title(), value)
        else:
            st.info("The latest run has no KPI payload yet.")

        run_options = run_frame["id"].tolist()
        selected_comparison_runs = st.multiselect(
            "Select runs to compare for this job",
            options=run_options,
            default=run_options[: min(3, len(run_options))],
        )
        if len(selected_comparison_runs) >= 2:
            comparison = fetch_json(
                "/runs/compare",
                method="POST",
                payload={"run_ids": selected_comparison_runs},
            )
            delta_frame = pd.DataFrame(comparison["deltas"])
            if not delta_frame.empty:
                st.markdown("### Run Deltas")
                st.dataframe(delta_frame, use_container_width=True, hide_index=True)

        rerun_parameters = st.text_area(
            "Rerun parameters JSON",
            value="{}",
            key="rerun_parameters",
            help="Optional parameter overrides for a fresh rerun of the selected job.",
        )
        if st.button("Queue Rerun"):
            try:
                rerun_payload = {"parameters": json.loads(rerun_parameters)}
                fetch_json(f"/jobs/{selected_job}/rerun", method="POST", payload=rerun_payload)
                st.success("Rerun queued.")
            except json.JSONDecodeError as exc:
                st.error(f"Invalid rerun JSON: {exc}")
            except requests.RequestException as exc:
                st.error(f"Failed to queue rerun: {exc}")

        source_run_id = st.selectbox(
            "Replay source run",
            options=run_options,
            index=0,
            key="replay_source_run",
        )
        replay_parameters = st.text_area(
            "Replay parameter overrides JSON",
            value="{}",
            key="replay_parameters",
            help="Parameter overrides applied on top of the selected source run.",
        )
        if st.button("Queue Replay"):
            try:
                replay_payload = {"parameters": json.loads(replay_parameters)}
                fetch_json(
                    f"/runs/{source_run_id}/replay",
                    method="POST",
                    payload=replay_payload,
                )
                st.success("Replay queued.")
            except json.JSONDecodeError as exc:
                st.error(f"Invalid replay JSON: {exc}")
            except requests.RequestException as exc:
                st.error(f"Failed to queue replay: {exc}")

st.subheader("Compare Runs")
run_ids_text = st.text_input("Run IDs", placeholder="run-id-1,run-id-2")
if st.button("Compare") and run_ids_text.strip():
    run_ids = [run_id.strip() for run_id in run_ids_text.split(",") if run_id.strip()]
    try:
        comparison = fetch_json("/runs/compare", method="POST", payload={"run_ids": run_ids})
    except requests.RequestException as exc:
        st.error(f"Comparison request failed: {exc}")
    else:
        st.json(comparison)

st.subheader("Audit Trail")
if audit_frame.empty:
    st.info("No audit events captured yet.")
else:
    st.dataframe(audit_frame, use_container_width=True, hide_index=True)
