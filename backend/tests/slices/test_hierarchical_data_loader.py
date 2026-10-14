import os
import sys
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

# Add backend directory to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.services.salesforce_service import salesforce_service
from app.services.topological_data_planner import topological_data_planner
from app.services.agents.data_loader_agent import data_loader_agent
from app.services.access_verifier_service import access_verifier_service

async def run_hierarchical_loader_tests():
    print("=" * 75)
    print("RUNNING UNIVERSAL HIERARCHICAL DATA LOADER ENGINE VERIFICATION SUITE")
    print("=" * 75)

    passed = 0
    failed = 0

    # ─────────────────────────────────────────────────────────────────────────
    # Test 1: SObject Relationship Introspection
    # ─────────────────────────────────────────────────────────────────────────
    rel1 = salesforce_service.get_sobject_relationships("Cycle_Plan_Channel__c")
    lookups = rel1.get("lookups", [])
    if len(lookups) >= 2 and any(l.get("relationship_name") == "Cycle_Plan_Target__r" for l in lookups) and any(l.get("relationship_name") == "Cycle_Channel__r" for l in lookups):
        print("[PASS] [Test 1: Dual-parent relationship introspection for Cycle_Plan_Channel__c]")
        print(f"       Lookups discovered: {[l['relationship_name'] for l in lookups]}\n")
        passed += 1
    else:
        print(f"[FAIL] [Test 1: Failed to introspect dual-parent lookups for Cycle_Plan_Channel__c: {lookups}]\n")
        failed += 1

    # ─────────────────────────────────────────────────────────────────────────
    # Test 2: Topological DAG Execution Schedule Planning
    # ─────────────────────────────────────────────────────────────────────────
    mock_workbook_data = {
        "Cycles": {"records": [{"Name": "Q4 2026", "External_Id__c": "CYC-01"}]},
        "Cycle Channels": {"records": [{"Name": "Onsite Visit", "Cycle__c": "CYC-01", "External_Id__c": "CHAN-01"}]},
        "Cycle Products": {"records": [{"Name": "CardioRelief", "Cycle_Channel__c": "CHAN-01", "External_Id__c": "PROD-01"}]},
        "Cycle Plans": {"records": [{"Name": "Territory Plan A", "Cycle__c": "CYC-01", "External_Id__c": "PLAN-01"}]},
        "Doctor Targets": {"records": [{"Name": "Dr. Smith", "Cycle_Plan__c": "PLAN-01", "External_Id__c": "TARGET-01"}]},
        "Plan Channels": {"records": [{"Name": "Onsite Visit Plan", "Cycle_Plan_Target__c": "TARGET-01", "Cycle_Channel__c": "CHAN-01", "External_Id__c": "CPC-01"}]},
        "Plan Products": {"records": [{"Name": "CardioRelief Visit", "Cycle_Plan_Channel__c": "CPC-01", "Cycle_Product__c": "PROD-01", "External_Id__c": "CPP-01"}]}
    }

    stages = topological_data_planner.plan_execution_stages(mock_workbook_data)
    stage_objs = [s["object_name"] for s in stages]

    if len(stages) >= 4 and "Cycle__c" in stage_objs and "Cycle_Plan_Product__c" in stage_objs:
        cyc_idx = stage_objs.index("Cycle__c")
        cpp_idx = stage_objs.index("Cycle_Plan_Product__c")
        if cyc_idx < cpp_idx:
            print("[PASS] [Test 2: Topological DAG dependency ordering passed (Roots before Junctions)]")
            print(f"       Stages: {stage_objs}\n")
            passed += 1
        else:
            print(f"[FAIL] [Test 2: Topological order invalid: Cycle__c ({cyc_idx}) after Cycle_Plan_Product__c ({cpp_idx})]\n")
            failed += 1
    else:
        print(f"[FAIL] [Test 2: Topological planner returned invalid stages: {stage_objs}]\n")
        failed += 1

    # ─────────────────────────────────────────────────────────────────────────
    # Test 3: Data Loader Agent Execution via Topological Execution
    # ─────────────────────────────────────────────────────────────────────────
    mock_ticket = {
        "key": "TEST-HIER-01",
        "fields": {
            "summary": "Bulk hierarchical cycle plan load",
            "description": "Multi-level spreadsheet attached",
            "attachment": [{"filename": "Cycle_Planning_Data.xlsx", "content": "https://jira.mock/att"}]
        }
    }

    def mock_bulk_upsert(obj_name, records, upsert_field=None):
        succ = []
        for idx, r in enumerate(records):
            mock_id = f"a00MOCK00000{idx+1:03d}{abs(hash(obj_name)) % 100:02d}"
            succ.append({"index": idx + 1, "salesforce_id": mock_id, "action": "insert", "url": f"https://mock/{mock_id}"})
        return {"inserted_count": len(records), "failed_count": 0, "success_records": succ, "failed_records": []}

    with patch("app.services.jira_service.jira_service.get_issue", return_value=mock_ticket), \
         patch("httpx.AsyncClient.get") as mock_get, \
         patch("app.services.sheet_parser_service.sheet_parser_service.parse_sheet_bytes") as mock_parser, \
         patch.object(salesforce_service, "bulk_insert_or_upsert", side_effect=mock_bulk_upsert), \
         patch.object(salesforce_service, "_connected", False):

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = b"MOCK_EXCEL_BYTES"
        mock_get.return_value = mock_resp

        mock_parser.return_value = {
            "success": True,
            "total_rows": 7,
            "columns": ["Name", "External_Id__c"],
            "sample_preview": [{"Name": "Q4 Plan"}],
            "records": [{"Name": "Q4 Plan", "External_Id__c": "PLAN-101"}],
            "sheet_data": mock_workbook_data
        }

        exec_res = await data_loader_agent.load_from_jira_ticket("TEST-HIER-01")

        if exec_res.get("status") == "completed" and exec_res.get("inserted_count", 0) > 0:
            print("[PASS] [Test 3: Data Loader Agent hierarchical stage execution completed successfully]")
            print(f"       Inserted Count: {exec_res.get('inserted_count')} | File: {exec_res.get('filename')}\n")
            passed += 1
        else:
            print(f"[FAIL] [Test 3: Data Loader Agent execution failed: {exec_res}]\n")
            failed += 1

    # ─────────────────────────────────────────────────────────────────────────
    # Test 4: Post-Load Fail-Closed Readback Verification
    # ─────────────────────────────────────────────────────────────────────────
    verify_res = access_verifier_service.verify_hierarchical_load(stages, {"ticket_id": "TEST-HIER-01", "inserted_count": 7, "failed_count": 0})
    if verify_res.get("verified", False) and len(verify_res.get("mismatches", [])) == 0:
        print("[PASS] [Test 4: Fail-closed readback verification passed on clean hierarchical insertion]")
        print(f"       Inserted: {verify_res.get('total_inserted')} | Verified: {verify_res.get('verified')}\n")
        passed += 1
    else:
        print(f"[FAIL] [Test 4: Readback verification failed unexpectedly: {verify_res}]\n")
        failed += 1

    print("=" * 75)
    print(f"RESULTS: {passed} PASSED, {failed} FAILED (TOTAL {passed + failed})")
    print("=" * 75)
    return failed == 0

if __name__ == "__main__":
    success = asyncio.run(run_hierarchical_loader_tests())
    sys.exit(0 if success else 1)
