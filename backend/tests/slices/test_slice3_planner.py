import pandas as pd
from app.services.salesforce_metadata_service import salesforce_metadata_service
from app.services.relational_graph_builder import relational_graph_builder
from app.services.relational_planner import relational_planner

objects = [
    'Cycle__c',
    'Cycle_Channel__c',
    'Cycle_Product__c',
    'Cycle_Plan__c',
    'Cycle_Plan_Target__c',
    'Cycle_Plan_Channel__c',
    'Cycle_Plan_Product__c'
]

print("=== SLICE 3 TEST: LOOKUP RESOLVER & DRY-RUN PLANNER ===")

# 1. Read Golden Workbook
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

print("1. Computing Dry-Run Plan for Golden Workbook...")
plan = relational_planner.resolve_and_plan(sheet_data, load_order, graph, is_delete_mode=False)

print("\n--- DRY RUN EXECUTION PLAN ---")
print(f"Total Creates: {plan['total_creates']}")
print(f"Total Updates: {plan['total_updates']}")
print(f"Total Deletes: {plan['total_deletes']}")
print(f"Total Skips:   {plan['total_skips']}")

print("\nPer-Object Plan Metrics:")
for obj in load_order:
    op = plan['object_plans'].get(obj, {})
    print(f"  [{obj}] Total: {op.get('total_rows', 0)} | Creates: {op.get('creates', 0)} | Updates: {op.get('updates', 0)} | Deletes: {op.get('deletes', 0)}")

# Check golden row totals
assert plan['object_plans']['Cycle__c']['total_rows'] == 4
assert plan['object_plans']['Cycle_Channel__c']['total_rows'] == 12
assert plan['object_plans']['Cycle_Product__c']['total_rows'] == 16
assert plan['object_plans']['Cycle_Plan__c']['total_rows'] == 4
assert plan['object_plans']['Cycle_Plan_Target__c']['total_rows'] == 20
assert plan['object_plans']['Cycle_Plan_Channel__c']['total_rows'] == 60
assert plan['object_plans']['Cycle_Plan_Product__c']['total_rows'] == 80

total_expected = 4 + 12 + 16 + 4 + 20 + 60 + 80
assert (plan['total_creates'] + plan['total_updates']) == total_expected, f"Total plan count must be {total_expected}"

print("\n[SUCCESS] SLICE 3 RESOLVER & PLANNER TEST PASSED SUCCESSFULLY!")
