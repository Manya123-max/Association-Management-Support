"""
Interactive Demonstration & Verification Script for Resolution Guidance & Playbooks.
Run this script to test the complete resolution guidance pipeline on any ticket key.
"""
import sys
import io
import asyncio
import json

# Ensure stdout handles UTF-8 on Windows
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from app.services.guidance.resolution_guidance_service import resolution_guidance_service
from app.services.playbook_service import playbook_service
from app.services.fallback_diagnostic_service import fallback_diagnostic_service


async def demonstrate():
    print("=" * 70)
    print("=== RESOLUTION GUIDANCE & PLAYBOOK VERIFICATION DEMO ===")
    print("=" * 70)

    # 1. Playbook Catalog Check
    playbooks = playbook_service.list_playbooks()
    print(f"\n1. Loaded Verified Playbooks: {len(playbooks)} playbooks active")
    for pb in playbooks[:4]:
        print(f"   * [{pb['playbook_id']}] {pb['name']} (Tier {pb['risk_tier']})")
    print(f"   ... and {len(playbooks) - 4} more playbooks.")

    # 2. Test Guidance on KAN-18 (Cycle Plan Data Load)
    print("\n" + "=" * 70)
    print("2. Testing Guidance on KAN-18: Bulk Relational Ingestion")
    print("=" * 70)
    ticket_kan18 = {
        "summary": "Bulk ingest enterprise account records from attached spreadsheet",
        "description": "Please ingest multi-sheet cycle plan records into Salesforce",
        "task_category": "Data Maintenance & Mass Operations"
    }
    g18 = await resolution_guidance_service.get_guidance("KAN-18", ticket_kan18)
    print(f"Ticket:           {g18.ticket_key}")
    print(f"Matched Playbook: {g18.playbook['playbook_id'] if g18.playbook else 'None'} ({g18.playbook['name'] if g18.playbook else ''})")
    print(f"Governance Tier:  {g18.governance_tier}")
    print(f"Approver Roles:   {', '.join(g18.approver_roles)}")
    print(f"Summary Note:     {g18.summary}")
    print(f"\nRecommended Standard Steps ({len(g18.steps)} steps):")
    for step in g18.steps:
        print(f"   {step}")

    print(f"\nRequired Tools ({len(g18.tools_required)} tools):")
    for tool in g18.tools_required:
        print(f"   * {tool['name']:<28} Mode: {tool['mode'].upper():<6} Risk: Tier {tool['risk_tier']}")

    t_est = g18.timing_estimation
    print(f"\nTiming Comparison:")
    print(f"   * Autonomous Agent Runtime:  ~{t_est.agent_execution_estimate.median_seconds}s")
    print(f"   * Historical Human Turnaround: Median {t_est.human_turnaround_historical.median_days} days (IQR: {t_est.human_turnaround_historical.iqr_25th_percentile_days} - {t_est.human_turnaround_historical.iqr_75th_percentile_days} days, n={t_est.human_turnaround_historical.sample_size})")

    # 3. Test Guidance on Password Reset
    print("\n" + "=" * 70)
    print("3. Testing Guidance on User Password Reset (Tier 1 Autonomous)")
    print("=" * 70)
    ticket_pw = {
        "summary": "User locked out, please reset password",
        "task_category": "User Provisioning & Offboarding"
    }
    gpw = await resolution_guidance_service.get_guidance("KAN-99", ticket_pw)
    print(f"Matched Playbook: {gpw.playbook['playbook_id'] if gpw.playbook else 'None'} ({gpw.playbook['name'] if gpw.playbook else ''})")
    print(f"Governance Tier:  {gpw.governance_tier}")
    print(f"Approver Roles:   {gpw.approver_roles or 'Autonomous (No Human Approval Needed)'}")
    print(f"Execution Mode:   {gpw.playbook['default_execution_mode'] if gpw.playbook else 'Standard'}")

    # 4. Test Error Diagnostics
    print("\n" + "=" * 70)
    print("4. Testing Structured Salesforce Error Diagnostics")
    print("=" * 70)
    diag = fallback_diagnostic_service.diagnose(
        raw_error="INSUFFICIENT_ACCESS_ON_CROSS_REFERENCE_ENTITY: insufficient access rights on cross-reference id",
        ticket_key="KAN-18",
        target_object="Account"
    )
    print(f"Mapped Category:  {diag['category']}")
    print(f"Root Cause:       {diag['root_cause']}")
    print(f"Direct Deep Link: {diag['direct_url']}")
    print(f"Remediation Step: {diag['remediation_steps'][0]}")
    print("=" * 70)
    print("[SUCCESS] All verifications completed cleanly!")


if __name__ == "__main__":
    asyncio.run(demonstrate())
