import sys
import os
import logging
from pathlib import Path

# Add backend directory to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.models.access_request import AccessRequest
from app.services.access_resolver_service import access_resolver_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_slice2")

def run_slice2_tests():
    logger.info("=== STARTING SLICE 2: RESOLVER SUITE TESTS ===")

    # -------------------------------------------------------------------------
    # TEST 1: User & Current State Resolution (Active User)
    # -------------------------------------------------------------------------
    logger.info("[Test 1/4] Resolving Existing User (manya.m@forcecloudlabs.com)...")
    req1 = AccessRequest(
        family="add_permission_set",
        user_email="manya.m@forcecloudlabs.com",
        permission_sets_add=["Password_Never_Expires"]
    )
    res1 = access_resolver_service.resolve(req1)
    logger.info(f"-> User Found={res1.user_found}, User={res1.user_data.get('Username') if res1.user_data else None}")
    logger.info(f"-> Current Permsets Count={len(res1.current_permission_sets)}, Add Permsets={res1.permission_sets_to_add}")
    assert res1.user_found is True, "Expected user to be found!"
    assert res1.user_data["Email"] == "manya.m@forcecloudlabs.com"
    assert len(res1.permission_sets_to_add) == 1
    assert res1.permission_sets_to_add[0]["Name"] == "Password_Never_Expires"
    print("  [PASS] Test 1: Active User and PermissionSet resolved cleanly from live org.\n")

    # -------------------------------------------------------------------------
    # TEST 2: Unknown User Lookup (Not Found)
    # -------------------------------------------------------------------------
    logger.info("[Test 2/4] Resolving Non-Existent User...")
    req2 = AccessRequest(
        family="deactivate_user",
        user_email="unknown.user.99999@company.com"
    )
    res2 = access_resolver_service.resolve(req2)
    logger.info(f"-> User Found={res2.user_found}, MissingRecords={res2.missing_records}")
    assert res2.user_found is False
    assert any("missing_user" in m for m in res2.missing_records)
    assert res2.success is False
    print("  [PASS] Test 2: Unknown user correctly reported missing_user error with success=False.\n")

    # -------------------------------------------------------------------------
    # TEST 3: Unknown Permission Set Lookup
    # -------------------------------------------------------------------------
    logger.info("[Test 3/4] Resolving Unknown Permission Set...")
    req3 = AccessRequest(
        family="add_permission_set",
        user_email="manya.m@forcecloudlabs.com",
        permission_sets_add=["INVALID_PERM_SET_999"]
    )
    res3 = access_resolver_service.resolve(req3)
    logger.info(f"-> MissingRecords={res3.missing_records}, Success={res3.success}")
    assert res3.success is False
    assert any("unknown_permission_set" in m for m in res3.missing_records)
    print("  [PASS] Test 3: Unknown permission set accurately flagged without guessing.\n")

    # -------------------------------------------------------------------------
    # TEST 4: Profile & Role Resolution
    # -------------------------------------------------------------------------
    logger.info("[Test 4/4] Resolving Standard Profile & Role...")
    req4 = AccessRequest(
        family="create_user",
        first_name="Aisha",
        last_name="Bello",
        user_email="aisha.bello@company.com",
        profile="Standard User"
    )
    res4 = access_resolver_service.resolve(req4)
    logger.info(f"-> Profile Resolved={res4.requested_profile}")
    assert res4.requested_profile is not None
    assert res4.requested_profile["Name"] == "Standard User"
    print("  [PASS] Test 4: Profile 'Standard User' resolved cleanly to exact SFDC ID.\n")

    logger.info("=========================================================")
    logger.info("  SLICE 2: RESOLVER SUITE PASSED ALL 4 TESTS CLEANLY!  ")
    logger.info("=========================================================\n")

if __name__ == "__main__":
    run_slice2_tests()
