import sys
from pathlib import Path

# Add backend directory to sys.path
backend_path = str(Path(__file__).resolve().parent.parent.parent)
if backend_path not in sys.path:
    sys.path.insert(0, backend_path)

import pytest
from app.services.agents.ticket_classifier import ticket_classifier

@pytest.mark.asyncio
async def test_classifier_all_canonical_tickets():
    test_tickets = [
        {'summary': 'Terms and Condition Changes', 'project_id': 'Clarien', 'expected_tier': 'L3', 'expected_mode': 'HUMAN_ESCALATE_L3'},
        {'summary': 'Employee Saver Enablement in Mobile Banking', 'project_id': 'Clarien', 'expected_tier': 'L2', 'expected_mode': 'WARNING_POPUP_L2'},
        {'summary': 'ISO Country Code Update', 'project_id': 'Clarien', 'expected_tier': 'L2', 'expected_mode': 'WARNING_POPUP_L2'},
        {'summary': 'Requesting access to CLM (DocuSign) in Salesforce', 'project_id': 'Wiley', 'expected_tier': 'L2', 'expected_mode': 'WARNING_POPUP_L2'},
        {'summary': 'Request test users in SFT2 environment', 'project_id': 'NRUCFC', 'expected_tier': 'L2', 'expected_mode': 'WARNING_POPUP_L2'},
        {'summary': 'Please reset my Salesforce password', 'project_id': 'Project_Alpha', 'expected_tier': 'L1', 'expected_mode': 'AUTONOMOUS_L1'},
        {'summary': 'Unable to add related party due to Entity already exists error', 'project_id': 'ABSA', 'expected_tier': 'L3', 'expected_mode': 'HUMAN_ESCALATE_L3'},
        {'summary': 'Reactivate user John Doe in sandbox', 'project_id': 'Wiley', 'expected_tier': 'L2', 'expected_mode': 'WARNING_POPUP_L2'}
    ]

    for t in test_tickets:
        res = await ticket_classifier.classify(t)
        assert res.tier == t['expected_tier'], f"Failed tier for {t['summary']}: got {res.tier}, expected {t['expected_tier']}"
        assert res.execution_mode == t['expected_mode'], f"Failed mode for {t['summary']}: got {res.execution_mode}, expected {t['expected_mode']}"
        assert res.decision_explanation is not None and len(res.decision_explanation) > 10, "Missing decision_explanation"
        assert res.basis_breakdown is not None, "Missing basis_breakdown"
        assert res.basis_breakdown.security, "Missing security basis explanation"
        assert res.basis_breakdown.technical_effort, "Missing technical effort basis explanation"
        assert res.basis_breakdown.governance_and_human_optimization, "Missing governance basis explanation"

if __name__ == "__main__":
    import asyncio
    asyncio.run(test_classifier_all_canonical_tickets())
