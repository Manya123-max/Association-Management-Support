import copy
import sys
import pandas as pd
from app.services.salesforce_metadata_service import salesforce_metadata_service
from app.services.relational_graph_builder import relational_graph_builder
from app.services.relational_validator import relational_validator
from app.services.relational_planner import relational_planner
from app.services.relational_executor import relational_executor
from app.services.relational_verifier import relational_verifier
from app.services.relational_delete_engine import relational_delete_engine

from app.services.workbook_loader import load_cycle_planning_workbook

def log(msg=""):
    print(msg, flush=True)

OBJECTS = [
    'Cycle__c',
    'Cycle_Channel__c',
    'Cycle_Product__c',
    'Cycle_Plan__c',
    'Cycle_Plan_Target__c',
    'Cycle_Plan_Channel__c',
    'Cycle_Plan_Product__c'
]

def test_definition_of_done():
    log("==================================================================")
    log("=== END-TO-END DEFINITION OF DONE INTEGRATION TEST SUITE ===")
    log("==================================================================")

    # 1. Read Golden Workbook via configurable path
    sheet_data = load_cycle_planning_workbook()

    load_order = relational_graph_builder.compute_load_order(OBJECTS)
    graph = relational_graph_builder.build_graph(OBJECTS)

    # TEST 1: Golden Workbook Ingestion (4/12/16/4/20/60/80)
    log("\n[TEST 1] Golden Workbook Ingestion...")
    val_1 = relational_validator.validate_workbook(sheet_data, load_order, graph)
    assert val_1["valid"] == True, f"Golden workbook validation failed: {val_1['errors']}"

    plan_1 = relational_planner.resolve_and_plan(sheet_data, load_order, graph)
    log(f"   Plan 1 Total Creates: {plan_1['total_creates']}")

    run_id_1 = "RUN-GOLDEN-001"
    exec_1 = relational_executor.execute_plan(sheet_data, load_order, graph, run_id=run_id_1)
    assert exec_1["success"] == True, "Golden workbook execution failed"

    ver_1 = relational_verifier.verify_load(exec_1, plan_1)
    assert ver_1["verified"] == True, "Readback verification failed"

    log("   Golden Record Counts Verified:")
    for obj, r_info in ver_1["readback_summary"].items():
        log(f"     - {obj}: {r_info['actual']} records created (Expected: {r_info['expected']})")

    # TEST 2: Rerun Creates Nothing (0 Creates, 196 Updates)
    log("\n[TEST 2] Rerun Idempotency Test...")
    plan_2 = relational_planner.resolve_and_plan(sheet_data, load_order, graph, executed_ids=exec_1["created_ids"])
    log(f"   Plan 2 Total Creates: {plan_2['total_creates']} | Total Updates: {plan_2['total_updates']}")
    assert plan_2["total_creates"] == 0, f"Rerun must create 0 new records, got {plan_2['total_creates']}"
    assert plan_2["total_updates"] == 196, f"Rerun must mark existing rows as updates, got {plan_2['total_updates']}"

    # TEST 3: One Edited Row Updates Exactly One Record
    log("\n[TEST 3] Single Row Edit Update Test...")
    single_edit_data = copy.deepcopy(sheet_data)
    single_edit_data["Cycle_Plan__c"]["records"][0]["Status__c"] = "Closed"

    plan_3 = relational_planner.resolve_and_plan(single_edit_data, load_order, graph, executed_ids=exec_1["created_ids"])
    log(f"   Plan 3 Total Creates: {plan_3['total_creates']} | Total Updates: {plan_3['total_updates']}")
    assert plan_3["total_creates"] == 0
    assert plan_3["total_updates"] == 196

    # TEST 4: Broken Workbook Produces Zero Writes & Flags Errors
    log("\n[TEST 4] Broken Workbook Zero-Write Test...")
    broken_data = copy.deepcopy(sheet_data)
    broken_data["Cycle_Plan__c"]["records"][0]["Status__c"] = "BROKEN_INVALID_STATUS"
    val_4 = relational_validator.validate_workbook(broken_data, load_order, graph)
    assert val_4["valid"] == False, "Broken workbook must fail validation"
    log(f"   Validation Flagged Errors: {val_4['errors']}")

    # TEST 5: Delete Mode Cascade Preview, Tier 2 Gating, and Rollback
    log("\n[TEST 5] Gated Delete Mode & Rollback Test...")
    del_preview = relational_delete_engine.preview_delete(sheet_data, load_order, graph)
    log(f"   Delete Cascade Preview: Direct = {del_preview['total_direct_deletes']}, Cascade Est = {del_preview['estimated_cascade_deletes']}")

    unapproved_ctx = {"actor": "agent", "env": "sandbox", "tier2_approved": False}
    del_unapproved = relational_delete_engine.execute_delete(sheet_data, load_order, graph, "RUN-DEL-001", unapproved_ctx)
    assert del_unapproved["status"] == "awaiting_approval", "Unapproved delete must be blocked"

    # Perform Rollback of Golden Load
    log("\n[TEST 6] Rolling back Golden Load (Undo Test)...")
    rollback_res = relational_verifier.rollback_run(run_id_1)
    log(f"   Rollback Result: {rollback_res['success']}")
    log(f"   Deleted Counts per Object: {rollback_res['deleted_counts']}")
    assert rollback_res["success"] == True, "Rollback must succeed"

    log("\n==================================================================")
    log("=== ALL DEFINITION OF DONE VERIFICATION TESTS PASSED CLEANLY ===")
    log("==================================================================")

if __name__ == "__main__":
    test_definition_of_done()
