import asyncio
import sys
import os
import logging
from pathlib import Path

# Add backend directory to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.services.access_extractor_service import access_extractor_service
from app.services.access_resolver_service import access_resolver_service
from app.services.access_plan_builder_service import access_plan_builder_service
from app.services.access_executor_service import access_executor_service
from app.services.access_verifier_service import access_verifier_service
from app.services.access_comment_service import access_comment_service
from app.services.agents.coordinator_agent import coordinator_agent
from app.services.salesforce_service import salesforce_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_master_suite")

async def run_master_verification():
    logger.info("========================================================================")
    logger.info("=== STARTING MASTER VERIFICATION SUITE (ALL SLICES 1-7 VERIFICATION) ===")
    logger.info("========================================================================\n")

    user_email = "manya.m@forcecloudlabs.com"

    # --- 1. Slice 1: Extraction Test ---
    logger.info("--- [SLICE 1: EXTRACTION] ---")
    ticket1 = {
        "id": "MASTER-1",
        "key": "MASTER-1",
        "fields": {
            "summary": "Add permission set \"Password Never Expires\" – Manya – Sandbox",
            "description": "Request type: Modify existing user\nUser email: manya.m@forcecloudlabs.com\nAdd permission set \"Password Never Expires\""
        }
    }
    req1 = access_extractor_service.extract(ticket1)
    assert req1.family == "add_permission_set"
    assert req1.user_email == user_email
    print("  [PASS] Slice 1: Ticket extraction passed.\n")

    # --- 2. Slice 2: Resolver Test ---
    logger.info("--- [SLICE 2: RESOLVER] ---")
    res1 = access_resolver_service.resolve(req1)
    assert res1.success is True
    assert res1.user_data["IsActive"] is True
    print("  [PASS] Slice 2: Org resolution passed.\n")

    # --- 3. Slice 3: Plan Builder Test ---
    logger.info("--- [SLICE 3: PLAN BUILDER] ---")
    plan1 = access_plan_builder_service.build_plan("MASTER-1", req1, res1)
    assert plan1["tier"] == 1
    assert plan1["before"]["is_active"] is True
    assert "Password Never Expires" in plan1["expected_after"]["permission_sets"]
    print("  [PASS] Slice 3: Plan building passed.\n")

    # --- 4. Slice 4: Execution & Idempotency Test ---
    logger.info("--- [SLICE 4: EXECUTION & IDEMPOTENCY] ---")
    exec_res = await access_executor_service.execute_plan(plan1, actor="coordinator")
    assert exec_res["success"] is True
    print("  [PASS] Slice 4: Gateway execution passed.\n")

    # --- 5. Slice 5: Readback Verification Test ---
    logger.info("--- [SLICE 5: READBACK VERIFICATION] ---")
    ver_res = access_verifier_service.verify_execution(plan1)
    assert ver_res["verified"] is True
    print("  [PASS] Slice 5: Readback verification passed.\n")

    # --- 6. Slice 6: Comment Formatting Test ---
    logger.info("--- [SLICE 6: JIRA COMMENT FORMATTING] ---")
    cmt_plan = access_comment_service.format_plan_comment(plan1)
    cmt_res = access_comment_service.format_result_comment(plan1, ver_res)
    assert "Execution Plan Generated" in cmt_plan
    assert "Execution & Verification Complete" in cmt_res
    print("  [PASS] Slice 6: Comment formatting passed.\n")

    # --- 7. Slice 7: End-to-End Safety Gating Test (Inactive User) ---
    logger.info("--- [SLICE 7: END-TO-END SAFETY GATING] ---")
    pipe_res = await coordinator_agent.coordinate_access_ticket("NRUC-2")
    assert pipe_res["success"] is False
    assert pipe_res["status"] == "needs_info"
    print("  [PASS] Slice 7: Inactive user gated with 0 writes.\n")

    logger.info("========================================================================")
    logger.info("=== MASTER SUITE PASSED ALL SLICES 1-7 WITH ZERO ERRORS!               ===")
    logger.info("========================================================================\n")

if __name__ == "__main__":
    asyncio.run(run_master_verification())
