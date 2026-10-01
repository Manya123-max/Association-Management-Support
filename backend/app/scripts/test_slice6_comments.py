import sys
import os
import logging
from pathlib import Path

# Add backend directory to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.services.access_comment_service import access_comment_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_slice6")

def run_slice6_tests():
    logger.info("=== STARTING SLICE 6: JIRA COMMENT FORMATTING TESTS ===")

    # Test 1: Plan Comment
    plan = {
        "ticket_key": "TEST-101",
        "env": "sandbox",
        "tier": 1,
        "requires_approval": False,
        "approval_reasons": ["All security policy guardrails passed."],
        "operations": [
            {"op": "assign_permission_set", "email": "test@example.com", "permission_set_name": "Sales User", "status": "pending"}
        ],
        "before": {"is_active": True, "profile": "Standard User", "permission_sets": []},
        "expected_after": {"is_active": True, "profile": "Standard User", "permission_sets": ["Sales User"]}
    }
    plan_comment = access_comment_service.format_plan_comment(plan)
    logger.info("Plan Comment Formatted:\n" + plan_comment)
    assert "Execution Plan Generated" in plan_comment
    assert "State Transition Plan" in plan_comment
    assert "Sales User" in plan_comment
    print("  [PASS] Test 1: Plan comment formatting passed cleanly.\n")

    # Test 2: Needs Info Comment
    needs_info_comment = access_comment_service.format_needs_info_comment(
        ["user_email"], ["Target user email not found in ticket text."]
    )
    logger.info("Needs Info Comment Formatted:\n" + needs_info_comment)
    assert "Action Required (Needs Info)" in needs_info_comment
    assert "`user_email`" in needs_info_comment
    assert "Zero writes have been performed" in needs_info_comment
    print("  [PASS] Test 2: Needs Info comment formatting passed cleanly.\n")

    # Test 3: Verified Result Comment
    verification = {
        "verified": True,
        "live_state": {"is_active": True, "profile": "Standard User", "permission_sets": ["Sales User"]}
    }
    result_comment = access_comment_service.format_result_comment(plan, verification)
    logger.info("Result Comment Formatted:\n" + result_comment)
    assert "Execution & Verification Complete" in result_comment
    assert "Ticket workflow transition: **Resolved**" in result_comment
    print("  [PASS] Test 3: Verified result comment formatting passed cleanly.\n")

    # Test 4: Mismatch Result Comment
    mismatch_verification = {
        "verified": False,
        "mismatches": ["Missing expected permission set(s) in live readback: ['Sales User']"]
    }
    mismatch_comment = access_comment_service.format_result_comment(plan, mismatch_verification)
    logger.info("Mismatch Comment Formatted:\n" + mismatch_comment)
    assert "Post-Write Readback Mismatch" in mismatch_comment
    assert "Needs Human" in mismatch_comment
    print("  [PASS] Test 4: Mismatch result comment formatting passed cleanly.\n")

    logger.info("=========================================================")
    logger.info("  SLICE 6: COMMENT SUITE PASSED ALL 4 TESTS CLEANLY!   ")
    logger.info("=========================================================\n")

if __name__ == "__main__":
    run_slice6_tests()
