import pandas as pd
from app.services.salesforce_metadata_service import salesforce_metadata_service
from app.services.relational_graph_builder import relational_graph_builder
from app.services.relational_delete_engine import relational_delete_engine
from app.services.policy import policy_engine

from app.services.workbook_loader import load_cycle_planning_workbook

OBJECTS = [
    'Cycle__c',
    'Cycle_Channel__c',
    'Cycle_Product__c',
    'Cycle_Plan__c',
    'Cycle_Plan_Target__c',
    'Cycle_Plan_Channel__c',
    'Cycle_Plan_Product__c'
]

def test_slice5_delete_mode():
    print("=== SLICE 5 TEST: DELETE MODE & TIER 2 POLICY APPROVAL ===")

    # 1. Read Golden Workbook via configurable path
    sheet_data = load_cycle_planning_workbook()

    load_order = relational_graph_builder.compute_load_order(OBJECTS)
    graph = relational_graph_builder.build_graph(OBJECTS)

    print("1. Computing Delete Dry-Run Preview & Cascade Estimates...")
    preview = relational_delete_engine.preview_delete(sheet_data, load_order, graph)

    print(f"   Total Direct Deletes: {preview['total_direct_deletes']}")
    print(f"   Direct Deletes by Object: {preview['direct_deletes_by_object']}")
    print(f"   Estimated Cascade Deletes: {preview['estimated_cascade_deletes']}")
    print(f"   Requires Tier 2 Approval: {preview['requires_tier2_approval']}")

    run_id = "RUN-DELETE-TEST-001"

    print("\n2. Attempting Execution WITHOUT Tier 2 Approval...")
    unapproved_ctx = {"actor": "agent", "env": "sandbox", "tier2_approved": False}
    unapproved_res = relational_delete_engine.execute_delete(sheet_data, load_order, graph, run_id, unapproved_ctx)

    print(f"   Unapproved Status: {unapproved_res['status']}")
    print(f"   Policy Reason:     {unapproved_res.get('reason')}")
    assert unapproved_res['status'] == "awaiting_approval", "Unapproved delete must be blocked and await Tier 2 approval"

    print("\n3. Attempting Execution WITH Tier 2 Approval...")
    approved_ctx = {"actor": "agent", "env": "sandbox", "tier2_approved": True, "approver": "manya.m@forcecloudlabs.com"}
    approved_res = relational_delete_engine.execute_delete(sheet_data, load_order, graph, run_id, approved_ctx)

    print(f"   Approved Success: {approved_res['success']}")
    print(f"   Deleted Summary:  {approved_res.get('deleted_summary')}")
    print(f"   Undo Snapshot Count: {approved_res.get('snapshot_count')}")

    assert approved_res['success'] == True, "Approved delete must execute successfully"

    print("\n[SUCCESS] SLICE 5 DELETE MODE & TIER 2 TEST PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_slice5_delete_mode()
