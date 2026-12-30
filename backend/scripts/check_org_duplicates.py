import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.services.salesforce_service import salesforce_service

def inspect_org_duplicates():
    salesforce_service.connect()
    sf = salesforce_service.sf
    if not sf:
        print("Salesforce not connected.")
        return

    objects = [
        "Cycle__c", "Cycle_Channel__c", "Cycle_Product__c",
        "Cycle_Plan__c", "Cycle_Plan_Target__c", "Cycle_Plan_Channel__c", "Cycle_Plan_Product__c"
    ]

    print("=" * 70)
    print("LIVE SALESFORCE ORG DUPLICATE INSPECTION REPORT")
    print("=" * 70)

    for obj in objects:
        total = sf.query(f"SELECT count() FROM {obj}")["totalSize"]
        try:
            records = sf.query(f"SELECT Id, Name FROM {obj} LIMIT 2000").get("records", [])
        except Exception as e:
            records = sf.query(f"SELECT Id FROM {obj} LIMIT 2000").get("records", [])

        unique_names = set()
        for r in records:
            name_val = r.get("Name") or r.get("Id")
            if name_val:
                unique_names.add(name_val)

        print(f"SObject: {obj:<22} | Total in Org: {total:<5} | Unique Names: {len(unique_names):<5} | Duplicates: {total - len(unique_names)}")

if __name__ == "__main__":
    from app.core.tenant_context import DEFAULT_TENANT, use_process_default

    use_process_default(DEFAULT_TENANT)
    inspect_org_duplicates()
