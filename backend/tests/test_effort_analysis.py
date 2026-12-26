"""
Tests for Historical Ticket Excel Upload, Exact Start-to-Complete Human Effort,
and Real Agent-Solved Jira Comparison.
"""

import io
import asyncio
import pandas as pd
import pytest

from app.services.effort_analysis_service import EffortAnalysisService, _resolve_column_map
from app.services import agent_run_store as run_store
from app.api.v1.effort_analysis import (
    upload_historical_tickets_sheet,
    get_actual_agent_benchmark,
    list_benchmark_datasets,
    get_benchmark_dataset,
    get_similar_ticket_matches
)


def run_coro(coro):
    import asyncio

    async def _run_isolated():
        try:
            return await coro
        finally:
            try:  # pooled asyncpg connections are bound to this loop; drop them before it closes
                from app.db.session import async_engine
                await async_engine.dispose()
            except Exception:
                pass
    return asyncio.run(_run_isolated())


def create_test_excel_bytes() -> bytes:
    rows = [
        {
            "ticket_id": "HIST-101",
            "title": "Reset locked Salesforce user password",
            "description": "User john@acme.com cannot log in.",
            "start_date": "2026-10-01 09:00:00",
            "complete_date": "2026-10-01 11:00:00",  # exact 2.0 hours (120 mins)
            "priority": "Medium",
            "issue_type": "Service Request",
            "category": "Identity & Access"
        },
        {
            "ticket_id": "HIST-102",
            "title": "NullPointerException in AccountTriggerHandler",
            "description": "Apex trigger throws System.NullPointerException.",
            "start_date": "2026-10-02 10:00:00",
            "complete_date": "2026-10-03 10:00:00",  # exact 24.0 hours (1440 mins)
            "priority": "High",
            "issue_type": "Bug",
            "category": "Apex Code"
        },
        {
            "ticket_id": "HIST-103",
            "title": "Bulk import 500 Case records from CSV",
            "description": "Missing complete date.",
            "start_date": "2026-10-04 08:00:00",
            "complete_date": None,
            "priority": "Low",
            "issue_type": "Task",
            "category": "Data Operations"
        }
    ]
    df = pd.DataFrame(rows)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Historical_Tickets")
    return buf.getvalue()


def test_column_alias_resolution():
    cols = ["Issue Key", "Summary", "Created At", "Resolved At", "Severity"]
    resolved = _resolve_column_map(cols)
    assert resolved["ticket_id"] == "Issue Key"
    assert resolved["title"] == "Summary"
    assert resolved["start_date"] == "Created At"
    assert resolved["complete_date"] == "Resolved At"
    assert resolved["priority"] == "Severity"


def test_exact_human_effort_and_real_agent_comparison(tmp_path, monkeypatch):
    import app.services.effort_analysis_service as eas_mod
    monkeypatch.setattr(eas_mod, "BENCHMARK_STORE_FILE", str(tmp_path / "effort_benchmarks.json"))

    # Mock real solved run in agent_run_store (3.0 seconds)
    monkeypatch.setattr(run_store, "get_all_runs", lambda: [
        {
            "ticket_id": "CRAFT-12",
            "summary": "Reset password for user",
            "priority": "Medium",
            "status": "completed",
            "duration_ms": 3000,
            "steps": [{"step": "1"}, {"step": "2"}],
            "classification": {"specialist_agent": "IdentityAccessAgent", "tier": "L1"}
        }
    ])

    svc = EffortAnalysisService()
    excel_bytes = create_test_excel_bytes()

    ds = svc.ingest_and_analyze_upload(excel_bytes, "historical_sample.xlsx", uploaded_by="tester@ams.internal")
    assert ds["analyzed_count"] == 3
    assert ds["summary"]["tickets_with_dates"] == 2
    assert ds["summary"]["tickets_missing_dates"] == 1
    # Exact average of 2.0h and 24.0h = 13.0h (780.0 mins)
    assert ds["summary"]["avg_human_hours"] == 13.0
    assert ds["summary"]["avg_human_minutes"] == 780.0

    t1 = next(t for t in ds["tickets"] if t["ticket_id"] == "HIST-101")
    assert t1["has_complete_dates"] is True
    assert t1["human_effort"]["duration_hours"] == 2.0
    assert t1["human_effort"]["duration_minutes"] == 120.0

    # Row missing complete_date must NOT invent a fake time
    t3 = next(t for t in ds["tickets"] if t["ticket_id"] == "HIST-103")
    assert t3["has_complete_dates"] is False
    assert t3["human_effort"]["duration_hours"] is None
    assert t3["human_effort"]["duration_minutes"] is None

    # Compare against real solved Jira runs
    agent_bench = run_coro(svc.get_actual_agent_solved_benchmark())
    assert agent_bench["total_solved_jira_tickets"] == 1
    assert agent_bench["avg_agent_duration_seconds"] == 3.0

    comp = svc.compute_human_vs_agent_comparison(ds["summary"], agent_bench)
    assert comp["can_compare"] is True
    assert comp["avg_human_hours"] == 13.0
    assert comp["avg_agent_seconds"] == 3.0
    assert comp["efficiency_gain_pct"] > 99.0

    # Similar-ticket matching: CRAFT-12 ("Reset password for user") should match HIST-101 ("Reset locked Salesforce user password")
    sim_res = run_coro(svc.match_jira_tickets_with_excel(ds["dataset_id"], agent_benchmark=agent_bench, min_similarity=0.15))
    assert sim_res["matched_summary"]["jira_tickets_with_matches"] == 1
    assert sim_res["matched_summary"]["matched_human_avg_hours"] == 2.0  # HIST-101 only (not HIST-102's 24h!)
    assert sim_res["matched_summary"]["can_compare"] is True
    j_match = sim_res["jira_matches"][0]
    assert j_match["jira_ticket_id"] == "CRAFT-12"
    assert j_match["similar_excel_tickets"][0]["excel_ticket_id"] == "HIST-101"
    assert "password" in j_match["similar_excel_tickets"][0]["matched_terms"]


def test_effort_analysis_api_endpoints(tmp_path, monkeypatch):
    import app.services.effort_analysis_service as eas_mod
    monkeypatch.setattr(eas_mod, "BENCHMARK_STORE_FILE", str(tmp_path / "effort_benchmarks_api.json"))
    eas_mod.effort_analysis_service._datasets.clear()

    excel_bytes = create_test_excel_bytes()

    class FakeUploadFile:
        def __init__(self, filename, data):
            self.filename = filename
            self._data = data

        async def read(self):
            return self._data

    upload = FakeUploadFile(filename="tickets_q3.xlsx", data=excel_bytes)

    ds = run_coro(upload_historical_tickets_sheet(
        file=upload,
        current_user={"email": "admin@ams.internal", "role": "admin"}
    ))
    ds_id = ds["dataset_id"]
    assert ds["analyzed_count"] == 3
    assert ds["summary"]["avg_human_hours"] == 13.0
    assert "agent_benchmark" in ds
    assert "comparison" in ds

    listed = run_coro(list_benchmark_datasets())
    assert len(listed) == 1

    fetched = run_coro(get_benchmark_dataset(ds_id, limit=10, offset=0))
    assert len(fetched["tickets"]) == 3

    bench = run_coro(get_actual_agent_benchmark())
    assert "solved_tickets" in bench

    sim_api = run_coro(get_similar_ticket_matches(ds_id))
    assert "matched_summary" in sim_api
    assert "jira_matches" in sim_api
