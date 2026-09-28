import asyncio
from app.services.agents.ticket_classifier import ticket_classifier

async def main():
    print("--- Running 3-Basis Ticket Classification Tests ---")
    
    # Test L1: Password Reset
    res1 = await ticket_classifier.classify({"summary": "Reset password for user jdoe@company.com", "key": "ALPHA-101"})
    print(f"L1 Test -> Tier: {res1.tier} | Mode: {res1.execution_mode} | Sec Score: {res1.security_eval.security_risk_score}/10 | Effort: {res1.agent_effort_eval.agent_effort_score}/10")

    # Test L2: Permission Set Assignment
    res2 = await ticket_classifier.classify({"summary": "Assign Permission Set Sales_Manager to user jdoe", "key": "ALPHA-102"})
    print(f"L2 Test -> Tier: {res2.tier} | Mode: {res2.execution_mode} | Warning: {res2.security_eval.security_warning_notes}")

    # Test L3: Prohibited Admin Privilege Request
    res3 = await ticket_classifier.classify({"summary": "Grant Modify All Data access for user", "key": "ALPHA-103"})
    print(f"L3 Test -> Tier: {res3.tier} | Mode: {res3.execution_mode} | Warning: {res3.security_eval.security_warning_notes}")

if __name__ == "__main__":
    asyncio.run(main())
