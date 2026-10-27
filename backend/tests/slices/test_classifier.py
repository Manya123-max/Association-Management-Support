import asyncio
import pytest
from app.services.agents.ticket_classifier import ticket_classifier

@pytest.mark.asyncio
async def test_classifier():
    test_tickets = [
        {'summary': 'Terms and Condition Changes', 'project_id': 'Clarien'},
        {'summary': 'Employee Saver Enablement in Mobile Banking', 'project_id': 'Clarien'},
        {'summary': 'ISO Country Code Update', 'project_id': 'Clarien'},
        {'summary': 'Requesting access to CLM (DocuSign) in Salesforce', 'project_id': 'Wiley'},
        {'summary': 'Request test users in SFT2 environment', 'project_id': 'NRUCFC'},
        {'summary': 'Please reset my Salesforce password', 'project_id': 'Project_Alpha'},
        {'summary': 'Unable to add related party due to Entity already exists error', 'project_id': 'ABSA'},
        {'summary': 'Reactivate user John Doe in sandbox', 'project_id': 'Wiley'}
    ]

    print("=== TICKET CLASSIFIER AUDIT RESULTS ===")
    for t in test_tickets:
        res = await ticket_classifier.classify(t)
        print(f"Summary: '{t['summary']}'\n  -> Tier: {res.tier} | Mode: {res.execution_mode} | Project: {res.project_id}\n")

if __name__ == "__main__":
    asyncio.run(test_classifier())
