import asyncio
import sys
import os
import logging
from pathlib import Path

# Add backend directory to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.services.agent_run_store import agent_run_store
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.jira_service import jira_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_approval")

async def test_approval_flow():
    logger.info("=== TESTING TIER 2 PLAN APPROVAL & EXECUTION ===")

    user_email = "manya.m@forcecloudlabs.com"
    ticket_key = "TEST-APPROVAL-1"

    plan = {
        "ticket_key": ticket_key,
        "issue_key": ticket_key,
        "family": "add_permission_set",
        "target_email": user_email,
        "target_user_id": "005NS00000nIPmvYAG",
        "tier": 2,
        "requires_approval": True,
        "approval_reasons": ["Tier 2 Approval Granted by Reviewer"],
        "operations": [
            {
                "op": "assign_permission_set",
                "email": user_email,
                "user_id": "005NS00000nIPmvYAG",
                "permission_set_name": "Password_Never_Expires",
                "status": "pending"
            }
        ],
        "before": {"is_active": True, "profile": "System Administrator", "permission_sets": []},
        "expected_after": {"is_active": True, "profile": "System Administrator", "permission_sets": ["Password Never Expires"]}
    }

    # Save pending plan
    await agent_run_store.save_pending_plan(ticket_key, plan)
    logger.info(f"Saved pending plan for {ticket_key}")

    # Retrieve and execute approved plan
    staged_plan = await agent_run_store.get_pending_plan(ticket_key)
    assert staged_plan is not None
    assert staged_plan["ticket_key"] == ticket_key

    exec_result = await agent_orchestrator.execute_approved_plan(staged_plan)
    logger.info(f"Execution result: {exec_result}")

    assert exec_result["status"] == "success"
    assert exec_result["verified"] is True

    print("\n  [PASS] Tier 2 Plan Approval & Execution test passed cleanly!\n")

if __name__ == "__main__":
    asyncio.run(test_approval_flow())
