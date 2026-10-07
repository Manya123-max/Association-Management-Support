import sys
import os
import argparse
import logging

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.services.salesforce_service import salesforce_service

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("sf_cleanup")

# Reverse dependency order (children deleted before parents)
PHARMASPHERE_OBJECTS_ORDER = [
    "Cycle_Plan_Product__c",
    "Cycle_Plan_Channel__c",
    "Cycle_Plan_Target__c",
    "Cycle_Plan__c",
    "Cycle_Product__c",
    "Cycle_Channel__c",
    "Cycle__c"
]

def delete_records_for_object(sf, obj_name: str, batch_size: int = 200) -> int:
    """Query and delete all records for a given custom object."""
    try:
        query_res = sf.query_all(f"SELECT Id FROM {obj_name}")
        records = query_res.get("records", [])
        if not records:
            logger.info(f"[{obj_name}] No records found.")
            return 0

        total_records = len(records)
        logger.info(f"[{obj_name}] Found {total_records} record(s). Deleting in batches...")

        deleted_count = 0
        obj_accessor = getattr(sf, obj_name, None)

        # Batch delete using simple_salesforce bulk or individual REST if bulk fails
        for i in range(0, total_records, batch_size):
            batch = records[i:i + batch_size]
            batch_data = [{"Id": r["Id"]} for r in batch]
            try:
                if hasattr(sf, "bulk") and hasattr(getattr(sf.bulk, obj_name, None), "delete"):
                    getattr(sf.bulk, obj_name).delete(batch_data)
                elif obj_accessor:
                    for r in batch_data:
                        obj_accessor.delete(r["Id"])
                else:
                    for r in batch_data:
                        sf.restful(f"sobjects/{obj_name}/{r['Id']}", method="DELETE")
                deleted_count += len(batch_data)
            except Exception as batch_err:
                logger.warning(f"[{obj_name}] Batch delete encountered error: {batch_err}. Falling back to single-record delete...")
                for r in batch_data:
                    try:
                        sf.restful(f"sobjects/{obj_name}/{r['Id']}", method="DELETE")
                        deleted_count += 1
                    except Exception as single_err:
                        logger.error(f"[{obj_name}] Failed to delete record {r['Id']}: {single_err}")

        logger.info(f"[{obj_name}] Successfully deleted {deleted_count}/{total_records} records.")
        return deleted_count
    except Exception as e:
        logger.error(f"[{obj_name}] Error querying/deleting: {e}")
        return 0

def cleanup_salesforce(dry_run: bool = False):
    logger.info("Connecting to Salesforce org...")
    if not salesforce_service.connect():
        logger.error("Could not authenticate with Salesforce org. Check credentials.")
        return

    sf = salesforce_service.sf
    logger.info(f"Connected to Salesforce instance: {sf.sf_instance}")

    # Inspect current record counts
    logger.info("--- Inspecting Current Record Counts ---")
    counts = {}
    total_to_delete = 0
    for obj in PHARMASPHERE_OBJECTS_ORDER:
        try:
            res = sf.query(f"SELECT COUNT(Id) cnt FROM {obj}")
            cnt = res["records"][0]["cnt"]
            counts[obj] = cnt
            total_to_delete += cnt
            logger.info(f"  {obj}: {cnt} records")
        except Exception as e:
            logger.warning(f"  {obj}: unable to query ({e})")
            counts[obj] = 0

    logger.info(f"Total PharmaSphere records found: {total_to_delete}")

    if dry_run:
        logger.info("[DRY RUN] No records were deleted. Run without --dry-run to delete.")
        return

    if total_to_delete == 0:
        logger.info("Org is already clean. Nothing to delete.")
        return

    logger.info("--- Starting Bulk Deletion in Reverse Dependency Order ---")
    grand_total_deleted = 0
    for obj in PHARMASPHERE_OBJECTS_ORDER:
        if counts.get(obj, 0) > 0:
            deleted = delete_records_for_object(sf, obj)
            grand_total_deleted += deleted

    logger.info(f"--- Deletion Complete! Total deleted records: {grand_total_deleted} ---")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Bulk delete PharmaSphere test records from Salesforce Org.")
    parser.add_argument("--dry-run", action="store_true", help="Inspect record counts without deleting.")
    args = parser.parse_args()
    cleanup_salesforce(dry_run=args.dry_run)
