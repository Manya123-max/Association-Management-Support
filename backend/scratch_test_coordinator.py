import asyncio
from app.services.agents.ticket_classifier import ticket_classifier

async def test_3basis_classification():
    print("=== Testing 3-Basis Classification Engine ===")
    
    # L1: Password Reset
    l1_ticket = {"key": "ALPHA-101", "fields": {"summary": "Password reset request for user jdoe@company.com"}}
    res1 = await ticket_classifier.classify(l1_ticket)
    print(f"L1 Result -> Tier: {res1.tier} | Mode: {res1.execution_mode} | Project: {res1.project_id}")

    # L2: Permission Set Assignment
    l2_ticket = {"key": "BETA-202", "fields": {"summary": "Assign Permission Set Sales_Manager to user"}}
    res2 = await ticket_classifier.classify(l2_ticket)
    print(f"L2 Result -> Tier: {res2.tier} | Mode: {res2.execution_mode} | Warning: {res2.security_eval.security_warning_notes}")

    # L3: Prohibited Admin Request
    l3_ticket = {"key": "GAMMA-303", "fields": {"summary": "Grant Modify All Data access to user"}}
    res3 = await ticket_classifier.classify(l3_ticket)
    print(f"L3 Result -> Tier: {res3.tier} | Mode: {res3.execution_mode} | Reason: {res3.complexity_reason}")

if __name__ == "__main__":
    asyncio.run(test_3basis_classification())
