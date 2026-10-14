import json
from app.services.salesforce_metadata_service import salesforce_metadata_service
from app.services.relational_graph_builder import relational_graph_builder

objects = [
    'Cycle__c',
    'Cycle_Channel__c',
    'Cycle_Product__c',
    'Cycle_Plan__c',
    'Cycle_Plan_Target__c',
    'Cycle_Plan_Channel__c',
    'Cycle_Plan_Product__c'
]

print("=== SLICE 1 TEST: METADATA & GRAPH BUILDER ===")
print("1. Introspecting Metadata...")
graph = relational_graph_builder.build_graph(objects)

print("\n2. Graph Summary per Object:")
for obj, info in graph.items():
    parents_summary = {
        f: f"{p['parent_object']} ({p['relationship_name']}, nillable={p['nillable']})"
        for f, p in info['parents'].items()
    }
    print(f"  [{obj}]")
    print(f"    - External ID field: {info['external_id']}")
    print(f"    - Writable field count: {len(info['writable'])}")
    print(f"    - Master-Detail fields: {info['master_detail']}")
    print(f"    - Parents: {parents_summary}")
    print(f"    - Picklists: {info['picklists']}")

print("\n3. Computing Topological Load Order:")
load_order = relational_graph_builder.compute_load_order(objects)
print(f"   Calculated Load Order: {load_order}")

assert len(load_order) == len(objects), "Load order length must match target objects"
assert load_order.index('Cycle__c') < load_order.index('Cycle_Channel__c'), "Cycle__c must come before Cycle_Channel__c"
assert load_order.index('Cycle_Plan_Target__c') < load_order.index('Cycle_Plan_Channel__c'), "Cycle_Plan_Target__c must come before Cycle_Plan_Channel__c"
assert load_order.index('Cycle_Plan_Channel__c') < load_order.index('Cycle_Plan_Product__c'), "Cycle_Plan_Channel__c must come before Cycle_Plan_Product__c"

print("\n[SUCCESS] SLICE 1 METADATA & GRAPH TEST PASSED SUCCESSFULLY!")
