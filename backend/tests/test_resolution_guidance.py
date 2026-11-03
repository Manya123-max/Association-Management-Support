import pytest
from app.services.fallback_diagnostic_service import fallback_diagnostic_service
from app.services.playbook_service import playbook_service
from app.services.guidance.resolution_guidance_service import resolution_guidance_service


def test_fallback_diagnostic_error_codes():
    """Verify fallback diagnostic correctly handles structured error codes without NameError."""
    # Test Pattern 1: Insufficient Access
    diag1 = fallback_diagnostic_service.diagnose(
        raw_error="INSUFFICIENT_ACCESS_ON_CROSS_REFERENCE_ENTITY: insufficient access rights on cross-reference id",
        ticket_key="KAN-18",
        target_object="Account"
    )
    assert diag1["category"] == "Insufficient Privileges / Missing FLS"
    assert "Setup" in diag1["remediation_steps"][0]

    # Test Pattern 2: Validation Rule Violation
    diag2 = fallback_diagnostic_service.diagnose(
        raw_error="FIELD_CUSTOM_VALIDATION_EXCEPTION: Account must have a valid billing country",
        ticket_key="KAN-18",
        target_object="Account"
    )
    assert diag2["category"] == "Validation Rule Violation"

    # Test Pattern 3: Required Field Missing
    diag3 = fallback_diagnostic_service.diagnose(
        raw_error="REQUIRED_FIELD_MISSING: Required fields are missing: [LastName]",
        ticket_key="KAN-18",
        target_object="Contact"
    )
    assert diag3["category"] == "Required Field Missing"


def test_playbook_service_catalog():
    """Verify all 15 operational YAML playbooks are loaded and validated."""
    playbooks = playbook_service.list_playbooks()
    assert len(playbooks) == 15

    # Test exact retrieval
    cycle_plan_pb = playbook_service.get_playbook("PB-DATA-04-CYCLE-PLAN")
    assert cycle_plan_pb is not None
    assert cycle_plan_pb.name == "Multi-Sheet Relational Ingestion (Cycle Plan DAG)"
    assert cycle_plan_pb.risk_tier == 2
    assert len(cycle_plan_pb.required_tools) == 4

    # Test keyword matching
    matched_pw = playbook_service.find_playbook("User Provisioning & Offboarding", "password reset for locked user")
    assert matched_pw is not None
    assert matched_pw.playbook_id == "PB-USER-04-PASSWORD"
    assert matched_pw.risk_tier == 1
    assert matched_pw.default_execution_mode == "Autonomous"


@pytest.mark.asyncio
async def test_resolution_guidance_assembly():
    """Verify resolution guidance assembles steps, tools, and turnaround statistics."""
    ticket_payload = {
        "summary": "Bulk ingest enterprise account records from attached spreadsheet",
        "description": "Please ingest multi-sheet cycle plan records into Salesforce",
        "task_category": "Data Maintenance & Mass Operations"
    }

    guidance = await resolution_guidance_service.get_guidance("KAN-18", ticket_payload)
    assert guidance.ticket_key == "KAN-18"
    assert guidance.playbook_matched is True
    assert guidance.playbook["playbook_id"] == "PB-DATA-04-CYCLE-PLAN"
    assert guidance.governance_tier == "Tier 2"
    assert len(guidance.steps) >= 3
    assert len(guidance.tools_required) >= 2
    assert "salesforce_admin" in guidance.approver_roles
    assert guidance.timing_estimation.agent_execution_estimate.median_seconds > 0

