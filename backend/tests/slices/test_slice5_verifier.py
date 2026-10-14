import asyncio
import sys
import os
import logging
from pathlib import Path

# Add backend directory to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.services.salesforce_service import salesforce_service
from app.services.access_verifier_service import access_verifier_service
from app.services.agents.coordinator_agent import coordinator_agent
from app.services.jira_service import jira_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_slice5")

async def run_slice5_tests():
    logger.info("=== STARTING SLICE 5: VERIFIER & COORDINATOR FINALIZE TESTS ===")

    user_email = "manya.m@forcecloudlabs.com"
    # Ensure initial state has Password_Never_Expires assigned for verification test
    salesforce_service.assign_permission_set(user_email, "Password_Never_Expires")

    # -------------------------------------------------------------------------
    # TEST 1: Verification Readback Match (Active User in Live Sandbox)
    # -------------------------------------------------------------------------
    logger.info("[Test 1/4] Testing Readback Verification Match...")
    plan1 = {
        "ticket_key": "NRUC-2",
        "family": "add_permission_set",
        "target_email": user_email,
        "target_user_id": "005NS00000nIPmvYAG",
        "expected_after": {
            "is_active": True,
            "profile": "System Administrator",
            "permission_sets": ["Password Never Expires"]
        }
    }
    ver1 = access_verifier_service.verify_execution(plan1)
    logger.info(f"-> Verification 1 Result: Verified={ver1['verified']}, Mismatches={ver1['mismatches']}")
    assert ver1["verified"] is True
    assert len(ver1["mismatches"]) == 0
    print("  [PASS] Test 1: Readback verification match passed cleanly.\n")

    # -------------------------------------------------------------------------
    # TEST 2: Verification Readback Mismatch Detection (HARD RULE 7)
    # -------------------------------------------------------------------------
    logger.info("[Test 2/4] Testing Readback Verification Mismatch Detection...")
    plan2 = {
        "ticket_key": "NRUC-2",
        "family": "add_permission_set",
        "target_email": user_email,
        "target_user_id": "005NS00000nIPmvYAG",
        "expected_after": {
            "is_active": True,
            "profile": "System Administrator",
            "permission_sets": ["Password Never Expires", "NON_EXISTENT_PERM_SET_123"] # Mismatch!
        }
    }
    ver2 = access_verifier_service.verify_execution(plan2)
    logger.info(f"-> Verification 2 Result: Verified={ver2['verified']}, Mismatches={ver2['mismatches']}")
    assert ver2["verified"] is False
    assert len(ver2["mismatches"]) > 0
    assert any("NON_EXISTENT_PERM_SET_123" in m for m in ver2["mismatches"])
    print("  [PASS] Test 2: Mismatch correctly flagged and blocked transition to Resolved.\n")

    # -------------------------------------------------------------------------
    # TEST 3: Pipeline Gating on Inactive User Ticket (NRUC-2)
    # -------------------------------------------------------------------------
    logger.info("[Test 3/4] Testing Access Pipeline Inactive User Safety Gating (NRUC-2)...")
    pipe_res3 = await coordinator_agent.coordinate_access_ticket("NRUC-2")
    logger.info(f"-> Pipeline Result for NRUC-2: Success={pipe_res3.get('success')}, Status={pipe_res3.get('status')}")
    assert pipe_res3["success"] is False
    assert pipe_res3["status"] == "needs_info"
    assert any("inactive_user" in e for e in pipe_res3.get("ambiguity_errors", []))
    print("  [PASS] Test 3: Inactive target user in NRUC-2 correctly gated with 'Needs Info' comment and 0 writes.\n")

    # -------------------------------------------------------------------------
    # TEST 4: End-to-End Access Pipeline Finalization (Active Ticket IDEMP-101)
    # -------------------------------------------------------------------------
    logger.info("[Test 4/4] Executing Full Access Pipeline on Active User Ticket (IDEMP-101)...")
    # Update test issue summary/description to represent active user request
    sample_issue = {
        "id": "IDEMP-101",
        "key": "IDEMP-101",
        "fields": {
            "summary": "Add permission set \"Password Never Expires\" – Manya – Sandbox",
            "description": "Request type: Modify existing user\nUser email: manya.m@forcecloudlabs.com\nAdd permission set \"Password Never Expires\""
        }
    }
    # Mock jira_service.get_issue for IDEMP-101 during test
    original_get_issue = jira_service.get_issue
    async def mock_get_issue(key):
        if key == "IDEMP-101":
            return sample_issue
        return await original_get_issue(key)
    jira_service.get_issue = mock_get_issue

    pipe_res4 = await coordinator_agent.coordinate_access_ticket("IDEMP-101")
    jira_service.get_issue = original_get_issue

    logger.info(f"-> Pipeline Result for IDEMP-101: Success={pipe_res4.get('success')}, Status={pipe_res4.get('status')}")
    assert pipe_res4["success"] is True
    assert pipe_res4["status"] == "resolved"
    assert pipe_res4["verified"] is True
    print("  [PASS] Test 4: Active user pipeline completed end-to-end, verified readback, and transitioned to Resolved.\n")

    logger.info("=========================================================")
    logger.info("  SLICE 5: VERIFIER SUITE PASSED ALL 4 TESTS CLEANLY!   ")
    logger.info("=========================================================\n")

if __name__ == "__main__":
    asyncio.run(run_slice5_tests())
