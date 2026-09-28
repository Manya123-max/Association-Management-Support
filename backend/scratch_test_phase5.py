import asyncio
from app.services.agents.coordinator_agent import coordinator_agent
from app.services.agents.agent_orchestrator import agent_orchestrator

async def test_phase5():
    print("=== Testing Phase 5: Warning Pop-Up & Approval Execution Flow ===")

    # 1. Stage a pending L2 approval plan via Coordinator Agent
    plan_res = await coordinator_agent.coordinate_ticket("BETA-505")
    print(f"Staged L2 Plan -> Status: {plan_res['status']} | Plan ID: {plan_res.get('plan_id')} | Warning: {plan_res.get('security_warning')}")

    # 2. Simulate Human Reviewer granting permission via approval execution
    plan_mock = {
        "issue_key": "BETA-505",
        "project_id": "Project_Beta",
        "proposed_plan": [
            {
                "step_number": 1,
                "target_system": "Salesforce",
                "action": "ASSIGN_PERM_SET",
                "object_name": "PermissionSetAssignment",
                "payload": {"permission_set": "Sales_Manager"},
                "risk_level": "MEDIUM"
            }
        ]
    }
    
    exec_res = await agent_orchestrator.execute_approved_plan(plan_mock)
    print(f"Approved Execution Result -> Primary SF ID: {exec_res['sf_id']} | Steps Executed: {exec_res['steps_executed']}")
    for s in exec_res['results']:
        print(f"  Step {s['step']}: {s['action']} -> Result: {s.get('result', {}).get('message')}")

if __name__ == "__main__":
    asyncio.run(test_phase5())
