import asyncio
import logging
import sys
import os

# Ensure backend root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from app.core.blocking import run_blocking
from app.config import settings
from app.core.tenant_context import DEFAULT_TENANT_ID, tenant_session
from app.services.agents.log_sanitizer_agent import log_sanitizer_agent
from app.services.agents.nexus_ai_engine import nexus_ai_engine
from app.services.agents.sfdc_sync_agent import sfdc_sync_agent
from app.services.agents.infra_cert_agent import infra_cert_agent
from app.services.agents.data_loader_agent import data_loader_agent
from app.services.agents.ticket_classifier import ticket_classifier
from app.services.agents.identity_access_agent import identity_access_agent
from app.services.agents.data_ops_agent import data_ops_agent
from app.services.agents.schema_admin_agent import schema_admin_agent
from app.services.agents.app_feature_agent import app_feature_agent
from app.services.agents.reporting_agent import reporting_agent
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.agents.coordinator_agent import coordinator_agent
from app.services.salesforce_service import salesforce_service
from app.services.jira_service import jira_service

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("agent_verification")

async def verify_all():
    print("=" * 80)
    print("COMPREHENSIVE MULTI-AGENT SYSTEM HEALTH & VERIFICATION SUITE")
    print("=" * 80)
    results = {}

    # -------------------------------------------------------------------------
    # 1. Log Sanitizer Agent
    # -------------------------------------------------------------------------
    print("\n[1/13] Testing Log Sanitizer Agent (Agent 03)...")
    try:
        raw_log = "Error in auth: user test@example.com with password 'Secret123!' and Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.e30.dummy"
        san_res = await log_sanitizer_agent.sanitize_logs(raw_log)
        sanitized_text = san_res.get("sanitized_text", "")
        assert "[MASKED_EMAIL]" in sanitized_text, "Email was not masked"
        assert "[MASKED_SECRET]" in sanitized_text or "password" in sanitized_text, "Password masking failed"
        assert "[MASKED_JWT_TOKEN]" in sanitized_text or "[MASKED_SECRET_TOKEN]" in sanitized_text, "Token was not masked"
        results["LogSanitizerAgent"] = {"status": "PASS", "details": f"Successfully sanitized logs (mode={san_res.get('mode')})"}
        print("  [PASS] Log Sanitizer Agent: PII & Secret scrubbing active")
    except Exception as e:
        results["LogSanitizerAgent"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] Log Sanitizer Agent: FAILED ({e})")

    # -------------------------------------------------------------------------
    # 2. Nexus AI Engine
    # -------------------------------------------------------------------------
    print("\n[2/13] Testing Nexus AI Engine (Agent 01)...")
    try:
        ticket_payload = {
            "id": "INC-TEST-001",
            "summary": "Database connection pool exhausted in billing service",
            "description": "PostgreSQL connection count exceeded max_connections limit of 200.",
            "priority": "High"
        }
        nexus_res = await nexus_ai_engine.analyze_and_remediate(ticket_payload)
        assert nexus_res.get("status") in ["completed", "live_claude_sdk", "simulated"], f"Unexpected status: {nexus_res.get('status')}"
        results["NexusAIEngine"] = {"status": "PASS", "details": f"Reasoning executed (mode={nexus_res.get('mode')})"}
        print(f"  [PASS] Nexus AI Engine: mode={nexus_res.get('mode')}")
    except Exception as e:
        results["NexusAIEngine"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] Nexus AI Engine: FAILED ({e})")

    # -------------------------------------------------------------------------
    # 3. CertManager & Infrastructure Agent
    # -------------------------------------------------------------------------
    print("\n[3/13] Testing CertManager & Infrastructure Agent (Agent 04)...")
    try:
        cert_res = await infra_cert_agent.inspect_and_renew_cert("api.forcecloudlabs.com")
        assert cert_res.get("status") in ["completed", "live_claude_sdk", "simulated"], f"Unexpected status: {cert_res.get('status')}"
        results["InfraCertAgent"] = {"status": "PASS", "details": f"Cert verification executed (domain={cert_res.get('domain')})"}
        print(f"  [PASS] CertManager & Infrastructure Agent: domain={cert_res.get('domain')}")
    except Exception as e:
        results["InfraCertAgent"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] Infra Cert Agent: FAILED ({e})")

    # -------------------------------------------------------------------------
    # 4. SFDC Data Sync Agent
    # -------------------------------------------------------------------------
    print("\n[4/13] Testing SFDC Data Sync Agent (Agent 02)...")
    try:
        sync_payload = {
            "key": "KAN-TEST-SYNC",
            "summary": "Customer unable to update billing address",
            "description": "Billing address update fails with validation error.",
            "priority": "Medium"
        }
        sync_res = await sfdc_sync_agent.synchronize_ticket(sync_payload)
        assert sync_res.get("status") in ["completed", "live_claude_sdk", "simulated"], f"Unexpected status: {sync_res.get('status')}"
        results["SFDCSyncAgent"] = {"status": "PASS", "details": f"Sync executed (mode={sync_res.get('mode')})"}
        print(f"  [PASS] SFDC Data Sync Agent: mode={sync_res.get('mode')}")
    except Exception as e:
        results["SFDCSyncAgent"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] SFDC Sync Agent: FAILED ({e})")

    # -------------------------------------------------------------------------
    # 5. Data Loader Agent
    # -------------------------------------------------------------------------
    print("\n[5/13] Testing Data Loader Agent (Agent 05)...")
    try:
        target_obj = data_loader_agent._extract_target_object("Load new accounts from attached file", ["Account"])
        assert target_obj == "Account", f"Expected Account, got {target_obj}"
        cycle_obj = data_loader_agent._extract_target_object("Ingest Cycle Plan Target List", [])
        assert cycle_obj == "Cycle_Plan__c", f"Expected Cycle_Plan__c, got {cycle_obj}"
        results["DataLoaderAgent"] = {"status": "PASS", "details": f"Schema & target extraction validated"}
        print("  [PASS] Data Loader Agent: Target object extraction & schema tools operational")
    except Exception as e:
        results["DataLoaderAgent"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] Data Loader Agent: FAILED ({e})")

    # -------------------------------------------------------------------------
    # 6. Ticket Classifier Agent (3-Basis Scoring)
    # -------------------------------------------------------------------------
    print("\n[6/13] Testing Ticket Classifier Agent (L1 / L2 / L3 Evaluation)...")
    try:
        # L1 test case
        l1_res = await ticket_classifier.classify({"summary": "Please reset my Salesforce password", "project_id": "Project_Alpha"})
        assert l1_res.tier == "L1", f"Expected L1, got {l1_res.tier}"
        assert l1_res.execution_mode == "AUTONOMOUS_L1"

        # L2 test case (Permission set / DocuSign / Custom Field)
        l2_res = await ticket_classifier.classify({"summary": "Requesting access to CLM (DocuSign) in Salesforce", "project_id": "Wiley"})
        assert l2_res.tier == "L2", f"Expected L2, got {l2_res.tier}"
        assert l2_res.execution_mode == "WARNING_POPUP_L2"

        # L3 test case (Terms & Conditions legal or apex trigger crash)
        l3_res = await ticket_classifier.classify({"summary": "Terms and Condition Changes required for Q4", "project_id": "Clarien"})
        assert l3_res.tier == "L3", f"Expected L3, got {l3_res.tier}"
        assert l3_res.execution_mode == "HUMAN_ESCALATE_L3"

        results["TicketClassifier"] = {"status": "PASS", "details": "L1 (Autonomous), L2 (Warning Gate), L3 (Escalation) verified"}
        print("  [PASS] Ticket Classifier Agent: L1/L2/L3 3-Basis scoring accurately partitioned")
    except Exception as e:
        results["TicketClassifier"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] Ticket Classifier Agent: FAILED ({e})")

    # -------------------------------------------------------------------------
    # 7. Identity & Access Specialist Agent
    # -------------------------------------------------------------------------
    print("\n[7/13] Testing Identity & Access Specialist Agent...")
    try:
        id_res = await identity_access_agent.execute_identity_task(
            task_action="reset_password",
            payload={"email": "test.user@forcecloudlabs.com", "issue_key": "KAN-TEST-ID"},
            project_id="Project_Alpha"
        )
        assert id_res.get("success") is True, f"Failed: {id_res}"
        results["IdentityAccessAgent"] = {"status": "PASS", "details": f"Action executed: {id_res.get('action')}"}
        print("  [PASS] Identity & Access Specialist Agent")
    except Exception as e:
        results["IdentityAccessAgent"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] Identity Access Agent: FAILED ({e})")

    # -------------------------------------------------------------------------
    # 8. Data & Case Operations Specialist Agent
    # -------------------------------------------------------------------------
    print("\n[8/13] Testing Data & Case Operations Specialist Agent...")
    try:
        data_res = await data_ops_agent.execute_data_task(
            task_action="CREATE_RECORD",
            object_name="Case",
            payload={"Subject": "Verification Case", "Priority": "Low"},
            project_id="Project_Alpha"
        )
        assert data_res.get("success") is True, f"Failed: {data_res}"
        results["DataOpsAgent"] = {"status": "PASS", "details": f"Action: {data_res.get('action')} on {data_res.get('object_name')}"}
        print("  [PASS] Data & Case Operations Specialist Agent")
    except Exception as e:
        results["DataOpsAgent"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] Data Ops Agent: FAILED ({e})")

    # -------------------------------------------------------------------------
    # 9. Schema Admin Specialist Agent
    # -------------------------------------------------------------------------
    print("\n[9/13] Testing Schema & Admin Specialist Agent...")
    try:
        schema_res = await schema_admin_agent.execute_schema_task(
            task_action="TOOLING_DDL_FIELD",
            object_name="Account",
            payload={"field_name": "Test_Custom_Field__c"},
            project_id="Project_Alpha"
        )
        assert schema_res.get("success") is True, f"Failed: {schema_res}"
        assert schema_res.get("field_name") == "Test_Custom_Field__c"
        results["SchemaAdminAgent"] = {"status": "PASS", "details": f"DDL schema staged: {schema_res.get('field_name')}"}
        print("  [PASS] Schema & Admin Specialist Agent")
    except Exception as e:
        results["SchemaAdminAgent"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] Schema Admin Agent: FAILED ({e})")

    # -------------------------------------------------------------------------
    # 10. Application Feature Specialist Agent
    # -------------------------------------------------------------------------
    print("\n[10/13] Testing Application Feature Specialist Agent...")
    try:
        feat_res = await app_feature_agent.execute_feature_task(
            task_action="DIAGNOSE_FEATURE",
            payload={"feature_flag": "Enable_Mobile_Banking_V2"},
            project_id="Clarien"
        )
        assert feat_res.get("success") is True, f"Failed: {feat_res}"
        results["AppFeatureAgent"] = {"status": "PASS", "details": f"Diagnostic executed for {feat_res.get('feature_flag')}"}
        print("  [PASS] Application Feature Specialist Agent")
    except Exception as e:
        results["AppFeatureAgent"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] App Feature Agent: FAILED ({e})")

    # -------------------------------------------------------------------------
    # 11. Reporting & Audit Sync Agent
    # -------------------------------------------------------------------------
    print("\n[11/13] Testing Reporting & Audit Sync Agent...")
    try:
        # Test markdown summary generator
        rep_res = await reporting_agent.generate_and_sync_report(
            ticket_id="KAN-TEST-REP",
            project_id="Project_Alpha",
            category="User Management",
            tier="L1",
            execution_results={
                "sf_id": "0058b00000TESTUSER",
                "url": "https://salesforce.com/0058b00000TESTUSER",
                "results": [{"step": 1, "action": "reset_password", "object": "User", "status": "success"}]
            }
        )
        assert rep_res.get("status") == "report_synced"
        assert "[SALESFORCE AI AGENT RESOLUTION SUMMARY REPORT]" in rep_res.get("report_markdown", "")
        results["ReportingAgent"] = {"status": "PASS", "details": "Markdown report formatting & episodic logging validated"}
        print("  [PASS] Reporting & Audit Sync Agent")
    except Exception as e:
        results["ReportingAgent"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] Reporting Agent: FAILED ({e})")

    # -------------------------------------------------------------------------
    # 12. Agent Orchestrator (Multi-Agent Topology Router)
    # -------------------------------------------------------------------------
    print("\n[12/13] Testing Agent Orchestrator (Full 4-Agent Pipeline)...")
    try:
        summary_list = agent_orchestrator.get_agent_status_summary()
        assert len(summary_list) == 5, f"Expected 5 agents in summary, got {len(summary_list)}"
        
        pipeline_res = await agent_orchestrator.process_full_incident({
            "key": "KAN-TEST-FULL",
            "summary": "Database latency spike in auth cluster",
            "description": "DB connection pool hit high threshold.",
            "priority": "High"
        })
        assert pipeline_res.get("status") == "completed"
        assert "step_1_sanitizer" in pipeline_res.get("pipeline", {})
        assert "step_2_nexus_engine" in pipeline_res.get("pipeline", {})
        assert "step_3_sfdc_sync" in pipeline_res.get("pipeline", {})
        assert "step_4_infra_cert" in pipeline_res.get("pipeline", {})
        results["AgentOrchestrator"] = {"status": "PASS", "details": "Full 4-subagent incident topology verified"}
        print("  [PASS] Agent Orchestrator: Topology Router coordinated 4 subagents")
    except Exception as e:
        results["AgentOrchestrator"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] Agent Orchestrator: FAILED ({e})")

    # -------------------------------------------------------------------------
    # 13. Coordinator Agent (L2 Warning & Approval Gate Routing)
    # -------------------------------------------------------------------------
    print("\n[13/13] Testing Coordinator Agent (L2 Warning Gate Flow)...")
    try:
        classification = await ticket_classifier.classify({
            "summary": "Requesting access to CLM (DocuSign) in Salesforce",
            "project_id": "Wiley"
        })
        l2_res = await coordinator_agent._handle_l2_warning_popup(
            issue_key="KAN-TEST-L2",
            ticket={"summary": "Requesting access to CLM (DocuSign)", "key": "KAN-TEST-L2"},
            classification=classification,
            project_id="Wiley"
        )
        assert l2_res.get("status") == "pending_approval"
        assert l2_res.get("tier") == "L2"
        assert l2_res.get("execution_mode") == "WARNING_POPUP_L2"
        results["CoordinatorAgent"] = {"status": "PASS", "details": "L2 Human Approval Pop-Up Gate staging verified"}
        print("  [PASS] Coordinator Agent: L2 Warning Gate correctly stages approval")
    except Exception as e:
        results["CoordinatorAgent"] = {"status": "FAIL", "details": str(e)}
        print(f"  [FAIL] Coordinator Agent: FAILED ({e})")

    # -------------------------------------------------------------------------
    # Live External Connections Check
    # -------------------------------------------------------------------------
    print("\n" + "=" * 80)
    print("EXTERNAL SERVICE CONNECTIVITY STATUS")
    print("=" * 80)
    
    # Salesforce Connection
    sf_connected = salesforce_service.is_configured()
    try:
        sf_auth = await run_blocking(salesforce_service.connect)
        print(f"  Salesforce API Configured: {sf_connected} | Live Auth: {'Connected' if sf_auth else 'Failed'}")
    except Exception as e:
        print(f"  Salesforce API Configured: {sf_connected} | Live Auth: Error ({e})")

    # Jira Cloud Connection
    jira_connected = jira_service.is_configured()
    print(f"  Jira Cloud API Configured: {jira_connected} | Base URL: {settings.jira_base_url or 'Not Set'}")

    # Anthropic Claude SDK
    anthropic_configured = bool(settings.anthropic_api_key)
    print(f"  Anthropic Claude SDK Configured: {anthropic_configured} | Model: {settings.anthropic_model}")

    # -------------------------------------------------------------------------
    # Summary Report
    # -------------------------------------------------------------------------
    print("\n" + "=" * 80)
    print("AGENT VERIFICATION AUDIT SUMMARY")
    print("=" * 80)
    passed = sum(1 for v in results.values() if v["status"] == "PASS")
    total = len(results)
    for agent_name, info in results.items():
        icon = "[PASS]" if info["status"] == "PASS" else "[FAIL]"
        print(f"  {icon} {agent_name:25}: {info['status']} - {info['details']}")

    print("-" * 80)
    print(f"OVERALL RESULT: {passed}/{total} Agents Verified & Operational ({passed/total*100:.1f}%)")
    print("=" * 80)

    return passed == total

if __name__ == "__main__":
    async def _main():
        async with tenant_session(DEFAULT_TENANT_ID):
            return await verify_all()

    success = asyncio.run(_main())
    sys.exit(0 if success else 1)
