import pandas as pd
from app.services.salesforce_metadata_service import salesforce_metadata_service
from app.services.relational_graph_builder import relational_graph_builder
from app.services.relational_planner import relational_planner
from app.services.relational_executor import relational_executor
from app.services.relational_verifier import relational_verifier

objects = [
    'Cycle__c',
    'Cycle_Channel__c',
    'Cycle_Product__c',
    'Cycle_Plan__c',
    'Cycle_Plan_Target__c',
    'Cycle_Plan_Channel__c',
    'Cycle_Plan_Product__c'
]

print("=== SLICE 4 TEST: LAYERED EXECUTOR & VERIFIER ===")

file_path = r"C:\Users\manya\Downloads\Cycle_Planning_Data.xlsx"
excel_file = pd.ExcelFile(file_path)

sheet_data = {}
for sheet_name in excel_file.sheet_names:
    df = pd.read_excel(file_path, sheet_name=sheet_name)
    sheet_data[sheet_name] = {
        "columns": list(df.columns),
        "records": df.to_dict(orient="records")
    }

load_order = relational_graph_builder.compute_load_order(objects)
graph = relational_graph_builder.build_graph(objects)

plan = relational_planner.resolve_and_plan(sheet_data, load_order, graph)
print(f"1. Planned Total Operations: {plan['total_creates']} Creates, {plan['total_updates']} Updates")

run_id = "RUN-TEST-SLICE4-001"
print(f"\n2. Executing Layered Plan (Run #{run_id})...")
exec_result = relational_executor.execute_plan(sheet_data, load_order, graph, run_id=run_id)

print(f"   Execution Success: {exec_result['success']}")
print(f"   Total Inserted: {exec_result['total_inserted']}")
print(f"   Total Failed:   {exec_result['total_failed']}")

print("\n3. Verifying Readback Counts...")
ver_result = relational_verifier.verify_load(exec_result, plan)
print(f"   Readback Verified: {ver_result['verified']}")
for obj, r_info in ver_result['readback_summary'].items():
    print(f"  [{obj}] Expected: {r_info['expected']} | Actual: {r_info['actual']} | Verified: {r_info['verified']}")

print("\n4. Saving Undo Log Snapshot...")
undo_file = relational_verifier.save_undo_log(run_id, exec_result['created_ids'])
print(f"   Undo Log File Created: {undo_file}")

assert exec_result['success'] == True, "Execution must succeed"
assert ver_result['verified'] == True, "Readback verification must pass"

print("\n[SUCCESS] SLICE 4 EXECUTOR & VERIFIER TEST PASSED SUCCESSFULLY!")
