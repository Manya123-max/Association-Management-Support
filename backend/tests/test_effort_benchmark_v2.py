"""
Comprehensive Tests for Effort Benchmark 2.0:
- BenchmarkCapabilityEngine (C1-C4 scoring, configurable weights, prohibited/external guardrails, opportunity generation)
- BenchmarkAnalyticsService (4-tab metrics, provenance, outcome categories, negative savings preservation, cohort separation, filters)
- EffortAnalysisService (SHA-256 deduplication per tenant, lazy capability backfill, drill-down, deletion, tenant isolation)
- Effort Benchmark 2.0 FastAPI endpoint handlers
"""

import io
import asyncio
import pandas as pd
import pytest
from fastapi import HTTPException

from app.models.effort_benchmark_models import (
    CapabilityCategory,
    CapabilityAssessmentWeights,
    MeasurementSource,
    OutcomeCategory,
    OpportunityPriority,
)
from app.services.benchmark_capability_engine import BenchmarkCapabilityEngine
from app.services.benchmark_analytics_service import BenchmarkAnalyticsService
from app.services.effort_analysis_service import EffortAnalysisService
from app.services import agent_run_store as run_store
from app.api.v1.effort_analysis import (
    upload_historical_tickets_sheet,
    get_benchmark_overview_v2,
    get_actual_ai_performance,
    get_capability_coverage,
    get_effort_comparison,
    get_automation_opportunities,
    get_ticket_drilldown,
    delete_benchmark_dataset,
    list_benchmark_datasets,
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


class FakeUploadFile:
    def __init__(self, filename: str, data: bytes):
        self.filename = filename
        self._data = data

    async def read(self) -> bytes:
        return self._data


def _make_excel_bytes(rows):
    df = pd.DataFrame(rows)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Tickets")
    return buf.getvalue()


def test_capability_engine_c1_c2_c3_and_weights():
    engine = BenchmarkCapabilityEngine()

    # 1. C1: Standard L1 password reset
    t_c1 = {
        "ticket_id": "T-C1",
        "title": "Reset locked Salesforce user password",
        "description": "User john@acme.com is locked out and needs a password reset.",
        "priority": "Medium",
        "category": "Identity & Access",
    }
    res_c1 = engine.assess_ticket(t_c1)
    assert res_c1.capability_category == CapabilityCategory.FULLY_AUTOMATABLE
    assert res_c1.capability_score >= 75.0
    assert res_c1.governance_tier == "L1"
    assert res_c1.subtype == "password_reset"
    assert "ops_reset_password" in res_c1.available_tools

    # 2. C2: L2 permission set or custom field DDL requiring approval
    t_c2 = {
        "ticket_id": "T-C2",
        "title": "Create custom field Membership_Tier__c on Account",
        "description": "Add a picklist custom field on Account object.",
        "priority": "Medium",
        "category": "Schema",
    }
    res_c2 = engine.assess_ticket(t_c2)
    assert res_c2.capability_category in (CapabilityCategory.AI_ASSISTED, CapabilityCategory.FULLY_AUTOMATABLE)
    assert res_c2.governance_tier == "L2"

    # 3. C3: External human-only task (hardware / core banking / AD)
    t_c3_ext = {
        "ticket_id": "T-C3-EXT",
        "title": "Replace broken laptop and issue physical office badge",
        "description": "User needs a new laptop and courier delivery.",
        "priority": "High",
        "category": "Hardware",
    }
    res_c3_ext = engine.assess_ticket(t_c3_ext)
    assert res_c3_ext.capability_category == CapabilityCategory.HUMAN_DEPENDENT
    assert len(res_c3_ext.missing_capabilities) > 0

    # 4. C3: Prohibited policy task
    t_c3_policy = {
        "ticket_id": "T-C3-POL",
        "title": "Grant System Administrator profile and Modify All Data",
        "description": "User requests system administrator access in production.",
        "priority": "High",
        "category": "Security",
    }
    res_c3_policy = engine.assess_ticket(t_c3_policy)
    assert res_c3_policy.capability_category == CapabilityCategory.HUMAN_DEPENDENT
    assert res_c3_policy.governance_tier == "L3"

    # 5. Configurable weights
    custom_weights = CapabilityAssessmentWeights(
        intent_recognition=10,
        specialist_agent_availability=10,
        tool_api_availability=30,
        sop_playbook_coverage=10,
        execution_capability=25,
        verification_capability=15,
    )
    assert custom_weights.total_weight == 100
    custom_engine = BenchmarkCapabilityEngine(weights=custom_weights)
    res_custom = custom_engine.assess_ticket(t_c1)
    assert res_custom.capability_score >= 75.0


def test_capability_engine_opportunity_generation():
    engine = BenchmarkCapabilityEngine()
    tickets = []
    for i in range(4):
        t = {
            "ticket_id": f"OP-{i}",
            "title": "Core banking SWIFT wire transfer reconciliation",
            "description": "Manual core banking wire transfer check.",
            "priority": "High",
            "has_complete_dates": True,
            "human_effort": {"duration_minutes": 180.0, "duration_hours": 3.0, "active_human_minutes": 90.0},
        }
        t["capability_assessment"] = engine.assess_ticket(t).model_dump()
        tickets.append(t)

    opps = engine.generate_opportunities(tickets)
    assert len(opps) >= 1
    opp = opps[0]
    assert opp.historical_ticket_volume == 4
    assert opp.potential_saving_hours is not None and opp.potential_saving_hours > 0
    assert opp.priority in (OpportunityPriority.HIGH, OpportunityPriority.MEDIUM, OpportunityPriority.LOW)


def test_analytics_service_empty_telemetry_and_negative_savings():
    engine = BenchmarkCapabilityEngine()

    t1 = {
        "ticket_id": "NEG-1",
        "title": "Reset locked Salesforce user password",
        "description": "Password reset",
        "priority": "Medium",
        "human_effort": {"duration_minutes": 60.0, "active_human_minutes": 10.0},
    }
    t1["capability_assessment"] = engine.assess_ticket(t1).model_dump()

    t2 = {
        "ticket_id": "UNPROC-1",
        "title": "Investigate Apex governor limit error",
        "description": "Apex CPU time limit exceeded",
        "priority": "High",
        "human_effort": {"duration_minutes": 240.0},
    }
    t2["capability_assessment"] = engine.assess_ticket(t2).model_dump()

    # Case A: No agent runs -> honest empty state, zero realized savings
    empty_agent_bench = {"solved_tickets": [], "all_runs": [], "total_solved_jira_tickets": 0}
    enriched_empty = BenchmarkAnalyticsService.build_execution_records([t1, t2], empty_agent_bench)
    actual_empty = BenchmarkAnalyticsService.compute_actual_ai_performance(enriched_empty, empty_agent_bench)
    assert actual_empty["has_actual_executions"] is False
    assert actual_empty["kpis"]["tickets_processed_by_agents"] == 0
    assert actual_empty["kpis"]["total_human_effort_displaced_minutes"] is None

    # Case B: NEG-1 was attempted by AI and failed / required 25 mins residual human rework (baseline was 10 mins active)
    # -> net work displaced must be -15.0 mins (NEVER clamped to 0)
    neg_agent_bench = {
        "solved_tickets": [],
        "all_runs": [
            {
                "ticket_id": "NEG-1",
                "status": "failed",
                "duration_ms": 12000,
                "residual_human_minutes": 25.0,
                "steps": [{"step": "1"}],
            }
        ],
        "total_solved_jira_tickets": 0,
    }
    enriched_neg = BenchmarkAnalyticsService.build_execution_records([t1, t2], neg_agent_bench)
    rec_neg = next(r for r in enriched_neg if r["ticket_id"] == "NEG-1")
    ex_neg = rec_neg["execution_record"]
    assert ex_neg["outcome_category"] == OutcomeCategory.ATTEMPTED_FAILED.value
    assert ex_neg["baseline_data_type"] == "human_active_effort"
    assert ex_neg["effort_displaced_minutes"] == -15.0

    # UNPROC-1 was never evaluated by AI
    rec_unproc = next(r for r in enriched_neg if r["ticket_id"] == "UNPROC-1")
    assert rec_unproc["execution_record"]["outcome_category"] == OutcomeCategory.NOT_EVALUATED.value
    assert rec_unproc["execution_record"]["baseline_data_type"] == "human_resolution_duration"

    actual_neg = BenchmarkAnalyticsService.compute_actual_ai_performance(enriched_neg, neg_agent_bench)
    assert actual_neg["kpis"]["total_human_effort_displaced_minutes"] == -15.0
    assert actual_neg["kpis"]["not_evaluated_count"] == 1


def test_analytics_service_filters_and_4_tabs():
    engine = BenchmarkCapabilityEngine()
    tickets = []
    for tid, title, prio, dur in [
        ("T-1", "Reset locked Salesforce user password", "Low", 45.0),
        ("T-2", "Replace broken laptop hardware", "High", 300.0),
    ]:
        t = {
            "ticket_id": tid,
            "title": title,
            "description": title,
            "priority": prio,
            "human_effort": {"duration_minutes": dur},
        }
        t["capability_assessment"] = engine.assess_ticket(t).model_dump()
        tickets.append(t)

    agent_bench = {
        "solved_tickets": [
            {"ticket_id": "T-1", "status": "completed", "duration_ms": 5000, "steps": [{"step": "1"}]}
        ],
        "all_runs": [
            {"ticket_id": "T-1", "status": "completed", "duration_ms": 5000, "steps": [{"step": "1"}]}
        ],
        "total_solved_jira_tickets": 1,
    }
    enriched = BenchmarkAnalyticsService.build_execution_records(tickets, agent_bench)

    # Filter by capability_category=HUMAN_DEPENDENT
    filtered = BenchmarkAnalyticsService.apply_filters(
        enriched, capability_category=CapabilityCategory.HUMAN_DEPENDENT.value
    )
    assert len(filtered) == 1
    assert filtered[0]["ticket_id"] == "T-2"

    cov = BenchmarkAnalyticsService.compute_capability_coverage(enriched)
    assert cov["denominator"] == 2
    assert cov["summary"]["fully_automatable_count"] >= 1
    assert cov["summary"]["human_dependent_count"] >= 1

    opp = BenchmarkAnalyticsService.compute_automation_opportunity(enriched)
    assert "Not Realized Savings" in opp["banner_label"]


def test_deduplication_tenant_isolation_and_v2_api(tmp_path, monkeypatch):
    import app.services.effort_analysis_service as eas_mod
    monkeypatch.setattr(eas_mod, "BENCHMARK_STORE_FILE", str(tmp_path / "effort_benchmarks.json"))

    monkeypatch.setattr(run_store, "get_all_runs", lambda: [
        {
            "ticket_id": "HIST-201",
            "summary": "Reset locked Salesforce user password",
            "priority": "Medium",
            "status": "completed",
            "duration_ms": 4000,
            "steps": [{"step": "1"}],
            "source": "agent_run_store",
            "classification": {"specialist_agent": "IdentityAccessAgent", "tier": "L1"},
        }
    ])

    excel_bytes = _make_excel_bytes([
        {
            "ticket_id": "HIST-201",
            "title": "Reset locked Salesforce user password",
            "description": "User locked out of Salesforce.",
            "start_date": "2026-10-01 09:00:00",
            "complete_date": "2026-10-01 11:00:00",
            "active_effort_minutes": 15,
            "priority": "Medium",
            "category": "Identity & Access",
        },
        {
            "ticket_id": "HIST-202",
            "title": "Core banking wire transfer investigation",
            "description": "External SWIFT transfer issue.",
            "start_date": "2026-10-02 09:00:00",
            "complete_date": "2026-10-02 15:00:00",
            "priority": "High",
            "category": "Banking",
        },
    ])

    user_a = {"email": "alice@tenantA.com"}
    # Upload 1 for tenant-a
    up1 = run_coro(
        upload_historical_tickets_sheet(
            file=FakeUploadFile("tickets.xlsx", excel_bytes),
            current_user=user_a,
            tenant_id="tenant-a",
        )
    )
    ds_id = up1["dataset_id"]
    assert up1["analyzed_count"] == 2

    # Upload 2 same file, same tenant -> deduplicated (returns existing dataset_id, count stays 1)
    up2 = run_coro(
        upload_historical_tickets_sheet(
            file=FakeUploadFile("tickets.xlsx", excel_bytes),
            current_user=user_a,
            tenant_id="tenant-a",
        )
    )
    assert up2["dataset_id"] == ds_id
    assert len(run_coro(list_benchmark_datasets(tenant_id="tenant-a"))) == 1

    # Upload 3 same file, different tenant -> separate dataset
    up3 = run_coro(
        upload_historical_tickets_sheet(
            file=FakeUploadFile("tickets.xlsx", excel_bytes),
            current_user={"email": "bob@tenantB.com"},
            tenant_id="tenant-b",
        )
    )
    assert up3["dataset_id"] != ds_id

    # Tenant isolation check: tenant-b cannot access tenant-a's dataset
    with pytest.raises(HTTPException) as exc_info:
        run_coro(get_benchmark_overview_v2(dataset_id=ds_id, tenant_id="tenant-b"))
    assert exc_info.value.status_code == 404

    # V2 endpoints for tenant-a
    ov = run_coro(get_benchmark_overview_v2(dataset_id=ds_id, tenant_id="tenant-a"))
    assert "actual_ai_performance" in ov
    assert "capability_coverage" in ov
    assert "human_vs_ai_comparison" in ov
    assert "automation_opportunity" in ov

    ap = run_coro(get_actual_ai_performance(dataset_id=ds_id, tenant_id="tenant-a"))
    assert ap["has_actual_executions"] is True

    cc = run_coro(get_capability_coverage(dataset_id=ds_id, tenant_id="tenant-a"))
    assert cc["denominator"] == 2

    ec = run_coro(get_effort_comparison(dataset_id=ds_id, tenant_id="tenant-a"))
    assert len(ec["cohort_comparisons"]) >= 1

    ao = run_coro(get_automation_opportunities(dataset_id=ds_id, tenant_id="tenant-a"))
    assert "opportunities" in ao

    drill = run_coro(get_ticket_drilldown(dataset_id=ds_id, ticket_id="HIST-201", tenant_id="tenant-a"))
    assert drill["ticket_id"] == "HIST-201"
    assert drill["capability_assessment"]["capability_category"] == CapabilityCategory.FULLY_AUTOMATABLE.value
    assert drill["execution_record"]["outcome_category"] == OutcomeCategory.AUTONOMOUS_SUCCESS.value

    # Delete dataset for tenant-a
    del_res = run_coro(delete_benchmark_dataset(dataset_id=ds_id, tenant_id="tenant-a"))
    assert del_res["deleted"] is True

    remaining_a = run_coro(list_benchmark_datasets(tenant_id="tenant-a"))
    assert len(remaining_a) == 0
