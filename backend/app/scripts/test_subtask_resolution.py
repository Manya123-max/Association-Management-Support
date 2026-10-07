import os
import sys
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

# Add backend directory to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.services.jira_service import jira_service
from app.services.agents.coordinator_agent import coordinator_agent

async def run_subtask_resolution_test():
    print("=" * 75)
    print("RUNNING MULTI-SUBTASK BATCH RESOLUTION VERIFICATION SUITE")
    print("=" * 75)

    passed = 0
    failed = 0

    mock_parent_ticket = {
        "key": "PARENT-100",
        "fields": {
            "summary": "Implement Q4 Territory Planning Cycle",
            "description": "Parent ticket with 2 subtasks attached",
            "subtasks": [
                {"key": "SUB-101", "fields": {"summary": "Provision Cycle Plan Objects", "status": {"name": "Open"}}},
                {"key": "SUB-102", "fields": {"summary": "Load Territory Target Data", "status": {"name": "Open"}}}
            ]
        }
    }

    mock_sub1 = {
        "key": "SUB-101",
        "fields": {
            "summary": "Provision Cycle Plan Objects",
            "description": "Task 1",
            "subtasks": []
        }
    }

    mock_sub2 = {
        "key": "SUB-102",
        "fields": {
            "summary": "Load Territory Target Data",
            "description": "Task 2",
            "subtasks": []
        }
    }

    async def mock_get_issue(key, force_refresh=False):
        clean = key.upper().strip()
        if clean == "PARENT-100":
            return mock_parent_ticket
        elif clean == "SUB-101":
            return mock_sub1
        elif clean == "SUB-102":
            return mock_sub2
        return {"key": clean, "fields": {"summary": "Mock", "subtasks": []}}

    async def mock_process_subtask(sub_key):
        return {
            "status": "completed",
            "inserted_count": 5,
            "failed_count": 0,
            "message": f"Successfully executed {sub_key}"
        }

    with patch.object(jira_service, "get_issue", side_effect=mock_get_issue), \
         patch.object(jira_service, "transition_issue", return_value={"transitioned": True}), \
         patch.object(jira_service, "add_comment", return_value={"status": "Added"}), \
         patch("app.services.claude_agent_service.claude_agent_service.process_jira_ticket", side_effect=mock_process_subtask):

        res = await coordinator_agent.coordinate_ticket("PARENT-100")

        if res.get("status") == "resolved" and res.get("total_subtasks") == 2 and res.get("succeeded_subtasks") == 2:
            print("[PASS] [Multi-subtask batch execution completed cleanly for PARENT-100]")
            print(f"       Total Subtasks: {res.get('total_subtasks')} | Succeeded: {res.get('succeeded_subtasks')}\n")
            passed += 1
        else:
            print(f"[FAIL] [Multi-subtask batch execution failed: {res}]\n")
            failed += 1

    print("=" * 75)
    print(f"RESULTS: {passed} PASSED, {failed} FAILED (TOTAL {passed + failed})")
    print("=" * 75)
    return failed == 0

if __name__ == "__main__":
    success = asyncio.run(run_subtask_resolution_test())
    sys.exit(0 if success else 1)
