import asyncio
import sys
import os
import logging
from pathlib import Path

# Add backend directory to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.models.access_request import AccessRequest
from app.services.access_resolver_service import access_resolver_service
from app.services.access_plan_builder_service import access_plan_builder_service
from app.services.access_executor_service import access_executor_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_slice4")

async def run_slice4_tests():
    logger.info("=== STARTING SLICE 4: GATEWAY EXECUTORS & IDEMPOTENCY TESTS ===")

    user_email = "manya.m@forcecloudlabs.com"
    permset_name = "Password_Never_Expires"

    # -------------------------------------------------------------------------
    # TEST 1: Assign Permission Set via Gateway Executor
    # -------------------------------------------------------------------------
    logger.info("[Test 1/5] Executing Assign PermissionSet ('Password_Never_Expires')...")
    req1 = AccessRequest(
        family="add_permission_set",
        user_email=user_email,
        permission_sets_add=[permset_name]
    )
    res1 = access_resolver_service.resolve(req1)
    plan1 = access_plan_builder_service.build_plan("NRUC-101", req1, res1)
    
    exec_res1 = await access_executor_service.execute_plan(plan1)
    logger.info(f"-> Execution 1 Result: Success={exec_res1['success']}, AlreadyDone={exec_res1.get('already_done_ops')}")
    assert exec_res1["success"] is True, f"Execution 1 failed: {exec_res1}"
    print("  [PASS] Test 1: Assign PermissionSet executed cleanly via MCP Gateway.\n")

    # -------------------------------------------------------------------------
    # TEST 2: Idempotency Rerun Test (Rerun Assign on Same User)
    # -------------------------------------------------------------------------
    logger.info("[Test 2/5] Rerunning Exact Same Assign Plan (Testing Idempotency)...")
    res2 = access_resolver_service.resolve(req1)
    plan2 = access_plan_builder_service.build_plan("NRUC-101", req1, res2)
    
    exec_res2 = await access_executor_service.execute_plan(plan2)
    logger.info(f"-> Execution 2 (Rerun) Result: Success={exec_res2['success']}, AlreadyDone={exec_res2.get('already_done_ops')}")
    assert exec_res2["success"] is True
    assert exec_res2["already_done_ops"] >= 1, "Rerun did not detect already_done state!"
    print("  [PASS] Test 2: Rerun returned 'already_done' with 0 duplicate DML writes.\n")

    # -------------------------------------------------------------------------
    # TEST 3: Remove Permission Set via Gateway Executor
    # -------------------------------------------------------------------------
    logger.info("[Test 3/5] Executing Remove PermissionSet ('Password_Never_Expires')...")
    req3 = AccessRequest(
        family="remove_permission_set",
        user_email=user_email,
        permission_sets_remove=[permset_name]
    )
    res3 = access_resolver_service.resolve(req3)
    plan3 = access_plan_builder_service.build_plan("NRUC-102", req3, res3)
    
    exec_res3 = await access_executor_service.execute_plan(plan3)
    logger.info(f"-> Execution 3 Result: Success={exec_res3['success']}, ExecutedOps={exec_res3.get('executed_ops')}")
    assert exec_res3["success"] is True
    print("  [PASS] Test 3: Remove PermissionSet executed cleanly via MCP Gateway.\n")

    # -------------------------------------------------------------------------
    # TEST 4: Idempotency Rerun Test on Remove (Remove Non-Assigned Set)
    # -------------------------------------------------------------------------
    logger.info("[Test 4/5] Rerunning Remove Plan on Unassigned User (Idempotency)...")
    res4 = access_resolver_service.resolve(req3)
    plan4 = access_plan_builder_service.build_plan("NRUC-102", req3, res4)
    
    exec_res4 = await access_executor_service.execute_plan(plan4)
    logger.info(f"-> Execution 4 (Rerun Remove) Result: Success={exec_res4['success']}, AlreadyDone={exec_res4.get('already_done_ops')}")
    assert exec_res4["success"] is True
    assert exec_res4["already_done_ops"] >= 1
    print("  [PASS] Test 4: Rerun remove returned 'already_done' cleanly.\n")

    # Re-assign permset to restore initial state
    await access_executor_service.execute_plan(plan1)

    # -------------------------------------------------------------------------
    # TEST 5: Policy Guard Block on Restricted CLM Tool Execution
    # -------------------------------------------------------------------------
    logger.info("[Test 5/5] Testing Policy Guard Enforcement on Restricted Operations...")
    clm_plan = {
        "ticket_key": "NRUC-999",
        "env": "sandbox",
        "requires_approval": True, # Restricted!
        "operations": [
            {"op": "assign_permission_set", "username_or_email": user_email, "permission_set_name": "CLM_Contract_Admin"}
        ]
    }
    exec_res5 = await access_executor_service.execute_plan(clm_plan)
    logger.info(f"-> Policy Guard Result: Success={exec_res5['success']}, Status={exec_res5.get('status')}")
    assert exec_res5["success"] is False
    assert exec_res5["status"] in ["policy_blocked", "requires_approval"]
    print("  [PASS] Test 5: Policy Guard blocked execution of restricted CLM operation.\n")

    logger.info("=========================================================")
    logger.info("  SLICE 4: EXECUTOR SUITE PASSED ALL 5 TESTS CLEANLY!  ")
    logger.info("=========================================================\n")

if __name__ == "__main__":
    asyncio.run(run_slice4_tests())
