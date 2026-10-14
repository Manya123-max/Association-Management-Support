import sys
import os
import logging
from pathlib import Path

# Add backend directory to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.models.access_request import AccessRequest
from app.services.access_resolver_service import AccessResolutionResult, access_resolver_service
from app.services.access_plan_builder_service import access_plan_builder_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_slice3")

def run_slice3_tests():
    logger.info("=== STARTING SLICE 3: PLAN BUILDER & TIER RULES TESTS ===")

    # -------------------------------------------------------------------------
    # TEST 1: Tier 1 L1 Plan (Add Standard Permission Set in Sandbox)
    # -------------------------------------------------------------------------
    logger.info("[Test 1/5] Building Plan for Standard PermSet in Sandbox...")
    req1 = AccessRequest(
        family="add_permission_set",
        user_email="manya.m@forcecloudlabs.com",
        permission_sets_add=["Password_Never_Expires"],
        environment="sandbox"
    )
    res1 = access_resolver_service.resolve(req1)
    plan1 = access_plan_builder_service.build_plan("NRUC-2", req1, res1)
    
    logger.info(f"-> Plan Tier={plan1['tier']}, RequiresApproval={plan1['requires_approval']}, Ops={len(plan1['operations'])}")
    assert plan1["tier"] == 1, f"Expected Tier 1, got {plan1['tier']}"
    assert plan1["requires_approval"] is False
    assert len(plan1["operations"]) == 1
    assert plan1["operations"][0]["op"] == "assign_permission_set"
    print("  [PASS] Test 1: Tier 1 L1 Plan built cleanly without approval required.\n")

    # -------------------------------------------------------------------------
    # TEST 2: Policy SFDC-SEC-POL-202 (CLM / DocuSign Entitlement Gating)
    # -------------------------------------------------------------------------
    logger.info("[Test 2/5] Testing Restricted CLM Entitlement Tier Gating...")
    req2 = AccessRequest(
        family="add_permission_set",
        user_email="manya.m@forcecloudlabs.com",
        permission_sets_add=["CLM_Contract_Administrator"],
        environment="sandbox"
    )
    res2 = AccessResolutionResult(
        success=True,
        user_found=True,
        user_data={"Id": "005NS00000nIPmvYAG", "Username": "manya.m@forcecloudlabs.com", "IsActive": True},
        permission_sets_to_add=[{"Id": "0PSCLM101", "Name": "CLM_Contract_Administrator", "Label": "CLM Contract Administrator"}]
    )
    plan2 = access_plan_builder_service.build_plan("NRUC-3", req2, res2)
    
    logger.info(f"-> Plan Tier={plan2['tier']}, RequiresApproval={plan2['requires_approval']}, Reasons={plan2['approval_reasons']}")
    assert plan2["tier"] == 2, f"Expected Tier 2, got {plan2['tier']}"
    assert plan2["requires_approval"] is True
    assert any("SFDC-SEC-POL-202" in r for r in plan2["approval_reasons"])
    print("  [PASS] Test 2: Restricted CLM entitlement correctly forced Tier 2 human approval.\n")

    # -------------------------------------------------------------------------
    # TEST 3: Admin Profile Policy Rule (System Administrator)
    # -------------------------------------------------------------------------
    logger.info("[Test 3/5] Testing Forbidden Admin Profile Request...")
    req3 = AccessRequest(
        family="create_user",
        user_email="admin.test@company.com",
        first_name="Admin",
        last_name="Test",
        profile="System Administrator",
        environment="sandbox"
    )
    res3 = AccessResolutionResult(success=True)
    plan3 = access_plan_builder_service.build_plan("NRUC-4", req3, res3)
    
    logger.info(f"-> Plan Tier={plan3['tier']}, RequiresApproval={plan3['requires_approval']}, Reasons={plan3['approval_reasons']}")
    assert plan3["tier"] == 2
    assert plan3["requires_approval"] is True
    assert any("System Administrator" in r for r in plan3["approval_reasons"])
    print("  [PASS] Test 3: System Administrator profile request blocked by policy rule.\n")

    # -------------------------------------------------------------------------
    # TEST 4: Production Environment Approver Rule
    # -------------------------------------------------------------------------
    logger.info("[Test 4/5] Testing Production Environment Approver Rule...")
    req4_no_app = AccessRequest(
        family="deactivate_user",
        user_email="manya.m@forcecloudlabs.com",
        environment="production",
        approver_email=None # Missing approver in prod!
    )
    res4 = access_resolver_service.resolve(req4_no_app)
    plan4 = access_plan_builder_service.build_plan("NRUC-5", req4_no_app, res4)
    
    logger.info(f"-> Prod Plan without Approver: Tier={plan4['tier']}, RequiresApproval={plan4['requires_approval']}")
    assert plan4["requires_approval"] is True
    assert any("Production environment" in r for r in plan4["approval_reasons"])
    print("  [PASS] Test 4: Production user modification without approver correctly forced approval.\n")

    # -------------------------------------------------------------------------
    # TEST 5: License Dependency Ordering (License BEFORE PermSet)
    # -------------------------------------------------------------------------
    logger.info("[Test 5/5] Testing License Dependency Ordering...")
    req5 = AccessRequest(
        family="add_permission_set",
        user_email="manya.m@forcecloudlabs.com",
        permission_sets_add=["SalesConsoleUser"]
    )
    res5 = AccessResolutionResult(
        success=True,
        user_found=True,
        user_data={"Id": "0051", "Username": "manya.m@forcecloudlabs.com", "IsActive": True},
        permission_sets_to_add=[{"Id": "0PS1", "Name": "SalesConsoleUser", "Label": "Sales Console User", "LicenseId": "0PL1"}],
        required_licenses=[{"Id": "0PL1", "DeveloperName": "SalesConsoleUserPsl", "MasterLabel": "Sales Console User"}]
    )
    plan5 = access_plan_builder_service.build_plan("NRUC-6", req5, res5)
    
    ops = plan5["operations"]
    logger.info(f"-> Operations list: {[o['op'] for o in ops]}")
    assert len(ops) == 2
    assert ops[0]["op"] == "assign_permission_set_license"
    assert ops[1]["op"] == "assign_permission_set"
    print("  [PASS] Test 5: License dependency correctly ordered License assignment before PermissionSet.\n")

    logger.info("=========================================================")
    logger.info("  SLICE 3: PLAN BUILDER SUITE PASSED ALL 5 TESTS CLEANLY!")
    logger.info("=========================================================\n")

if __name__ == "__main__":
    run_slice3_tests()
