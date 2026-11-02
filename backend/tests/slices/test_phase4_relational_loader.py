import sys
import os
import pytest
import logging
from unittest.mock import patch

# Force backend path into Python sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from app.services.relational_delete_engine import relational_delete_engine
from app.services.relational_executor import relational_executor
from app.services.relational_verifier import relational_verifier
from app.services.salesforce_service import salesforce_service
from app.services.policy import policy_engine

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_phase4_relational_loader")

def test_delete_mode_gating_flag_and_tier3_policy():
    """Proves delete mode is gated behind explicit delete_requested: True AND Tier 3 policy approval."""
    logger.info("--- 1. Testing Delete Mode Gating (delete_requested & Tier 3 Approval) ---")

    sheet_data = {
        "Account": {"records": [{"External_Id__c": "ACC-100", "Name": "Test Acc"}]}
    }
    load_order = ["Account"]
    graph = {"Account": {"external_id": "External_Id__c"}}
    run_id = "test_run_del_01"

    # Case 1: delete_requested flag is False or missing -> zero writes, delete_not_requested
    ctx_no_flag = {"actor": "agent", "env": "sandbox", "delete_requested": False}
    res1 = relational_delete_engine.execute_delete(sheet_data, load_order, graph, run_id, ctx=ctx_no_flag)
    assert res1["success"] is False
    assert res1["status"] == "delete_not_requested"
    assert res1["deleted_summary"] == {}
    logger.info("  [PASS] Delete blocked when delete_requested flag is False or missing")

    # Case 2: delete_requested is True, but approver missing -> Tier 3 approval required
    ctx_no_approver = {"actor": "agent", "env": "sandbox", "delete_requested": True}
    res2 = relational_delete_engine.execute_delete(sheet_data, load_order, graph, run_id, ctx=ctx_no_approver)
    assert res2["success"] is False
    assert res2["status"] == "awaiting_approval"
    assert res2["tier"] == 3
    logger.info("  [PASS] Delete blocked under Tier 3 approval policy when unapproved")

    # Case 3: delete_requested is True AND approved -> calls gateway bulk_delete_records
    ctx_approved = {"actor": "agent", "env": "sandbox", "delete_requested": True, "approver": "admin@company.com"}
    with patch.object(salesforce_service, "bulk_delete_records", return_value={"success": True, "deleted_count": 1, "snapshots": [{"object": "Account", "id": "001XX0001"}]}):
        res3 = relational_delete_engine.execute_delete(sheet_data, load_order, graph, run_id, ctx=ctx_approved)
        assert res3["success"] is True
        assert res3["status"] == "completed"
        assert res3["deleted_summary"]["Account"] == 1
    logger.info("  [PASS] Approved delete executed successfully through gateway")

def test_relational_executor_gateway_routing():
    """Proves relational executor routes DML through salesforce_service gateway."""
    logger.info("--- 2. Testing Relational Executor Gateway Routing ---")

    sheet_data = {
        "Account": {"records": [{"External_Id__c": "ACC-200", "Name": "Gateway Acc"}]}
    }
    load_order = ["Account"]
    graph = {"Account": {"external_id": "External_Id__c", "writable": {"Name": "Name", "External_Id__c": "External_Id__c"}}}
    run_id = "test_run_exec_01"

    with patch.object(salesforce_service, "bulk_insert_or_upsert", return_value={"inserted_count": 1, "failed_count": 0, "success_records": [{"salesforce_id": "001XX0002"}]}) as mock_gateway:
        res = relational_executor.execute_plan(sheet_data, load_order, graph, run_id)
        assert res["success"] is True
        assert res["total_inserted"] == 1
        assert mock_gateway.called, "DML MUST be routed through salesforce_service.bulk_insert_or_upsert gateway"
    logger.info("  [PASS] Relational DML routed through salesforce_service gateway")

def test_readback_verifier_verification():
    """Proves relational verifier verifies load metrics."""
    logger.info("--- 3. Testing Relational Readback Verifier ---")

    execution_results = {
        "layer_results": {
            "Account": {"inserted_count": 2, "created_ids": ["001XX1", "001XX2"]}
        }
    }
    plan = {}

    with patch.object(salesforce_service, "sf") as mock_sf:
        mock_sf.query.return_value = {"records": [{"cnt": 2}]}
        res = relational_verifier.verify_load(execution_results, plan)
        assert res["verified"] is True
        assert res["readback_summary"]["Account"]["actual"] == 2
    logger.info("  [PASS] Readback verifier successfully verified load metrics")

def run_all_tests():
    print("==================================================================")
    print("=== PHASE 4 TEST SUITE: RELATIONAL LOADER SECURITY HARDENING ===")
    print("==================================================================")
    test_delete_mode_gating_flag_and_tier3_policy()
    test_relational_executor_gateway_routing()
    test_readback_verifier_verification()
    print("\n[SUCCESS] ALL PHASE 4 RELATIONAL LOADER SECURITY TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    run_all_tests()
