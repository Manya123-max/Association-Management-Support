import copy
import pandas as pd
from app.services.salesforce_metadata_service import salesforce_metadata_service
from app.services.relational_graph_builder import relational_graph_builder
from app.services.relational_validator import relational_validator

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

def test_slice2_validator():
    print("=== SLICE 2 TEST: WORKBOOK VALIDATOR ===")

    # 1. Read golden workbook via configurable path
    sheet_data = load_cycle_planning_workbook()

    load_order = relational_graph_builder.compute_load_order(OBJECTS)
    graph = relational_graph_builder.build_graph(OBJECTS)

    print("1. Validating Golden Workbook (Cycle_Planning_Data.xlsx)...")
    val_result = relational_validator.validate_workbook(sheet_data, load_order, graph)
    print(f"   Golden Workbook Valid: {val_result['valid']}")
    if val_result['errors']:
        print(f"   Errors: {val_result['errors']}")
    assert val_result['valid'] == True, f"Golden workbook must be valid: {val_result['errors']}"

    print("\n2. Testing Broken Workbook Injection (Bad Picklist & Orphan Parent ID)...")
    broken_sheet_data = copy.deepcopy(sheet_data)
    # Inject bad picklist value in Cycle_Plan__c row 0
    broken_sheet_data['Cycle_Plan__c']['records'][0]['Status__c'] = 'INVALID_STATUS_VALUE'
    # Inject broken parent link in Cycle_Channel__c row 0
    broken_sheet_data['Cycle_Channel__c']['records'][0]['Cycle__r.External_Id__c'] = 'NON_EXISTENT_PARENT_123'

    broken_res = relational_validator.validate_workbook(broken_sheet_data, load_order, graph)
    print(f"   Broken Workbook Valid: {broken_res['valid']}")
    print(f"   Errors Caught ({len(broken_res['errors'])}):")
    for err in broken_res['errors']:
        print(f"     - {err}")

    assert broken_res['valid'] == False, "Broken workbook must fail validation"
    assert len(broken_res['errors']) >= 2, "Must catch both bad picklist and broken parent link errors"

    print("\n[SUCCESS] SLICE 2 VALIDATOR TEST PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_slice2_validator()
