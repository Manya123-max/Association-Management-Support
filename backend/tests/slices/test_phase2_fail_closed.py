import sys
import os
import pytest
import logging
from unittest.mock import patch

# Force backend path into Python sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from app.config import settings
from app.services.jira_service import jira_service
from app.services.salesforce_service import salesforce_service
from app.services.access_verifier_service import access_verifier_service, escape_soql_string

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_phase2_fail_closed")

def test_soql_injection_escaping():
    """Proves SOQL parameters are safely escaped to prevent SOQL injection."""
    logger.info("--- 1. Testing SOQL Parameter Escaping ---")
    payload = "attacker' OR '1'='1"
    escaped = escape_soql_string(payload)
    assert "\\'" in escaped
    assert escaped == "attacker\\' OR \\'1\\'=\\'1"
    logger.info("  [PASS] SOQL injection payload safely escaped")

def test_readback_verifier_fails_closed_when_disconnected():
    """Attack J Regression Test: Proves readback verifier returns verified=False when SF is unconfigured/disconnected."""
    logger.info("--- 2. Testing Readback Verifier Fail-Closed (Attack J) ---")
    
    with patch.object(salesforce_service, "_connected", False), \
         patch.object(salesforce_service, "sf", None), \
         patch.object(salesforce_service, "connect", return_value=False):
        
        plan = {
            "ticket_key": "KAN-FAIL-TEST",
            "target_email": "user@company.com",
            "expected_after": {"is_active": True}
        }
        res = access_verifier_service.verify_execution(plan)
        
        assert res["verified"] is False, "Verifier MUST fail closed (verified=False) when Salesforce is disconnected."
        assert len(res["mismatches"]) > 0, "Verifier MUST populate mismatches list with explicit failure reason."
        assert "unavailable" in res["mismatches"][0].lower() or "invalid" in res["mismatches"][0].lower()
        logger.info("  [PASS] Readback verifier returned verified=False on disconnected Salesforce API")

def test_jira_service_fails_closed_when_mocks_disabled():
    """Proves Jira operations raise RuntimeError when unconfigured and ALLOW_MOCKS=False."""
    logger.info("--- 3. Testing Jira Service Fail-Closed ---")
    
    original_allow_mocks = settings.allow_mocks
    try:
        settings.allow_mocks = False
        
        with patch.object(jira_service, "is_configured", return_value=False):
            # Test get_issue fail closed
            with pytest.raises(RuntimeError, match="mock mode disabled"):
                import asyncio
                asyncio.run(jira_service.get_issue("KAN-MOCK-TEST"))
            
            # Test search_issues fail closed
            with pytest.raises(RuntimeError, match="mock mode disabled"):
                import asyncio
                asyncio.run(jira_service.search_issues("project = TEST"))
            
            # Test create_issue fail closed
            with pytest.raises(RuntimeError, match="mock mode disabled"):
                import asyncio
                from app.models.ticket import JiraIssueCreateRequest
                asyncio.run(jira_service.create_issue(JiraIssueCreateRequest(summary="Test", description="Test", issue_type="Task", priority="High")))

            # Test transition_issue fail closed
            with patch.object(jira_service, "_guard", return_value=None):
                with pytest.raises(RuntimeError, match="mock mode disabled"):
                    import asyncio
                    asyncio.run(jira_service.transition_issue("KAN-1", "Done"))

        logger.info("  [PASS] All unconfigured Jira operations failed closed when ALLOW_MOCKS=False")
    finally:
        settings.allow_mocks = original_allow_mocks

def test_salesforce_service_fails_closed_when_mocks_disabled():
    """Proves Salesforce operations raise RuntimeError when unconfigured and ALLOW_MOCKS=False."""
    logger.info("--- 4. Testing Salesforce Service Fail-Closed ---")
    
    original_allow_mocks = settings.allow_mocks
    try:
        settings.allow_mocks = False
        
        with patch.object(salesforce_service, "is_configured", return_value=False), \
             patch.object(salesforce_service, "_connected", False), \
             patch.object(salesforce_service, "sf", None):
            
            # Test create_case fail closed
            with pytest.raises(RuntimeError, match="mock mode"):
                salesforce_service.create_case({"Subject": "Test Case"})
            
            # Test create_generic_record fail closed
            with pytest.raises(RuntimeError, match="mock mode"):
                with patch.object(salesforce_service, "_guard", return_value=None):
                    salesforce_service.create_generic_record("Account", {"Name": "Test Account"})
            
            # Test create_drug_demo_visit_record fail closed
            with pytest.raises(RuntimeError, match="mock mode"):
                salesforce_service.create_drug_demo_visit_record("Dr. Smith", "Boston", "ProductX")

        logger.info("  [PASS] All unconfigured Salesforce operations failed closed when ALLOW_MOCKS=False")
    finally:
        settings.allow_mocks = original_allow_mocks

def run_all_tests():
    print("==================================================================")
    print("=== PHASE 2 TEST SUITE: FAIL CLOSED (NO MOCK SUCCESS) ===")
    print("==================================================================")
    test_soql_injection_escaping()
    test_readback_verifier_fails_closed_when_disconnected()
    test_jira_service_fails_closed_when_mocks_disabled()
    test_salesforce_service_fails_closed_when_mocks_disabled()
    print("\n[SUCCESS] ALL PHASE 2 FAIL-CLOSED TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    run_all_tests()
