import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.services.salesforce_service import salesforce_service

def cleanup_all_duplicates():
    salesforce_service.connect()
    sf = salesforce_service.sf
    if not sf:
        print("Salesforce not connected.")
        return

    # Delete in reverse topological order (children first to avoid master-detail cascade errors)
    objects = [
        "Cycle_Plan_Product__c",
        "Cycle_Plan_Channel__c",
        "Cycle_Plan_Target__c",
        "Cycle_Product__c",
        "Cycle_Plan__c",
        "Cycle_Channel__c",
        "Cycle__c"
    ]

    print("=" * 70)
    print("STARTING LIVE SALESFORCE ORG COMPOSITE DUPLICATE CLEANUP")
    print("=" * 70)

    for obj in objects:
        try:
            records = sf.query(f"SELECT Id, Name, CreatedDate FROM {obj} ORDER BY CreatedDate ASC LIMIT 2000").get("records", [])
        except Exception:
            try:
                records = sf.query(f"SELECT Id, CreatedDate FROM {obj} ORDER BY CreatedDate ASC LIMIT 2000").get("records", [])
            except Exception as q_err:
                print(f"Skipping {obj} query due to API limit: {q_err}")
                continue

        seen_keys = set()
        ids_to_delete = []

        for r in records:
            key = r.get("Name") or r.get("Id")
            if key in seen_keys:
                ids_to_delete.append(r["Id"])
            else:
                seen_keys.add(key)

        print(f"Cleaning {obj:<22} | Total: {len(records):<4} | Keeping Unique: {len(seen_keys):<4} | Deleting: {len(ids_to_delete):<4}...")

        # Delete using composite API (up to 200 IDs per single HTTP request)
        deleted_count = 0
        for i in range(0, len(ids_to_delete), 200):
            chunk = ids_to_delete[i:i+200]
            try:
                sf.composite.delete(chunk, all_or_none=False)
                deleted_count += len(chunk)
            except Exception as comp_err:
                # Fallback to single delete
                sf_obj = getattr(sf, obj, None)
                if sf_obj:
                    for rec_id in chunk:
                        try:
                            sf_obj.delete(rec_id)
                            deleted_count += 1
                        except Exception:
                            pass

        print(f"-> Deleted {deleted_count} duplicate records from {obj}.")

    print("=" * 70)
    print("COMPOSITE DUPLICATE CLEANUP COMPLETED")
    print("=" * 70)

if __name__ == "__main__":
    from app.core.tenant_context import DEFAULT_TENANT, use_process_default

    use_process_default(DEFAULT_TENANT)
    cleanup_all_duplicates()
