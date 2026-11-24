"""
Test Suite: Unified Ticket Classification Across All Paths.
Verifies:
1. Authoritative classifier assigns consistent cluster, agent, and tier across list, detail, and execution.
2. Extensible operational subtypes and sub-cluster names are populated for all 7 clusters.
3. No keyword mismatch or regression between API retrieval and agent execution.
"""
import sys
from pathlib import Path
backend_path = str(Path(__file__).resolve().parent.parent)
if backend_path not in sys.path:
    sys.path.insert(0, backend_path)

import pytest
from app.services.agents.ticket_classifier import ticket_classifier
from app.api.v1.tickets import _resolve_ticket_classification


def run_sync(coro):
    try:
        return coro.send(None)
    except StopIteration as e:
        return e.value


def test_unified_classification_across_all_7_clusters():
    test_cases = [
        # Cluster 1
        ("Reset password for user john@company.com", 1, "IdentityAccessAgent", "password_reset"),
        ("Assign permission set 'Sales_Ops_Access' to jane@company.com", 1, "IdentityAccessAgent", "permission_set_assignment"),
        # Cluster 2
        ("Add custom field Region_Code__c to Account object", 2, "SchemaAdminAgent", "custom_field_ddl"),
        # Cluster 3
        ("Bulk import cycle plan targets from excel spreadsheet", 3, "DataLoaderAgent", "cycle_plan_ingestion"),
        # Cluster 4
        ("Rotate Okta SSO SAML certificate for sandbox environment", 4, "InfraCertAgent", "sso_saml_configuration"),
        # Cluster 5
        ("Fix middleware integration sync failure on MuleSoft CDC bus", 5, "SfdcSyncAgent", "middleware_sync"),
        # Cluster 6
        ("Unhandled NullPointerException in AccountStatementController Apex log", 6, "AppFeatureAgent", "apex_log_diagnostic"),
        # Cluster 7
        ("Create executive dashboard and BI analytics extract for quarterly sales", 7, "ReportingAgent", "dashboard_configuration"),
    ]

    for summary, exp_cluster, exp_agent, exp_subtype in test_cases:
        ticket_data = {
            "summary": summary,
            "project_id": "KAN",
            "fields": {"summary": summary, "priority": {"name": "Medium"}}
        }
        res = run_sync(ticket_classifier.classify(ticket_data))
        assert res.cluster_id == exp_cluster, f"Expected cluster {exp_cluster} for '{summary}', got {res.cluster_id}"
        assert res.specialist_agent == exp_agent, f"Expected agent {exp_agent} for '{summary}', got {res.specialist_agent}"
        assert res.subtype == exp_subtype, f"Expected subtype {exp_subtype} for '{summary}', got {res.subtype}"
        assert res.sub_cluster_name is not None and len(res.sub_cluster_name) > 0

        # Verify that API helper _resolve_ticket_classification produces identical values
        api_res = run_sync(_resolve_ticket_classification(ticket_data, "KAN"))
        assert api_res["cluster_id"] == exp_cluster
        assert api_res["specialist_agent"] == exp_agent
        assert api_res["subtype"] == exp_subtype
        assert api_res["tier"] == res.tier
        assert api_res["execution_mode"] == res.execution_mode


def test_extensible_subtypes_preserve_existing_risk_semantics():
    # L1 Routine
    l1_res = run_sync(ticket_classifier.classify({"summary": "Please reset password for intotech7@gmail.com"}))
    assert l1_res.tier == "L1"
    assert l1_res.execution_mode == "AUTONOMOUS_L1"
    assert l1_res.subtype == "password_reset"

    # L2 Gated Custom Field
    l2_res = run_sync(ticket_classifier.classify({"summary": "Add custom field Loyalty_Tier__c to Account"}))
    assert l2_res.tier == "L2"
    assert l2_res.execution_mode == "WARNING_POPUP_L2"
    assert l2_res.is_complex is True
    assert l2_res.subtype == "custom_field_ddl"

    # L3 Escalation
    l3_res = run_sync(ticket_classifier.classify({"summary": "Terms and Condition Changes requiring legal review"}))
    assert l3_res.tier == "L3"
    assert l3_res.execution_mode == "HUMAN_ESCALATE_L3"
    assert l3_res.security_eval.security_risk_score >= 8


if __name__ == "__main__":
    print("Running unified classification test suite...", flush=True)
    test_unified_classification_across_all_7_clusters()
    test_extensible_subtypes_preserve_existing_risk_semantics()
    print("🎉 ALL UNIFIED CLASSIFICATION TESTS PASSED!", flush=True)

