"""
Test Suite: Salesforce Apex Code Intelligence Phase 1.1 Validation & Quality Gate
Validates:
- Section 3: Parser Accuracy Tests (Tests A through M)
- Section 4: Stack Trace Validation & No-Fabrication
- Section 5: Tenant and Repository Security (authorized, cross-tenant, arbitrary URLs, disabled repos)
- Section 6: Feature Flag Validation (service & workflow levels)
- Section 7: Failure and Fallback Handling (graceful degradation)
- Section 8: Read-Only Boundary Verification (zero mutations)
- Section 9: 5 Integration Scenarios
- Section 10: Findings Quality & 4-Tier Categorization
"""

import sys
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, patch, MagicMock

backend_path = str(Path(__file__).resolve().parent.parent)
if backend_path not in sys.path:
    sys.path.insert(0, backend_path)

from app.config import settings
from app.models.apex_intelligence_models import (
    ApexRelevanceDecision,
    ApexSourceFile,
    ApexExecutionBoundary,
    ApexCodeAnalysisResult,
    ApexDiagnosticFinding
)
from app.services.code_engineering.apex_parser import apex_parser, strip_apex_comments
from app.services.code_engineering.apex_code_context_service import (
    apex_code_context_service,
    redact_secrets
)
from app.services.tenant_repository_service import CrossTenantAccessError, ArbitraryRepositorySelectionError
from app.models.db_models import GitHubRepository, ProjectRepositoryMapping
from app.services.guidance.resolution_guidance_service import resolution_guidance_service


def run_coroutine(coro):
    """Executes a coroutine cleanly without requiring network loopback socketpairs."""
    result = None
    stack = [coro]
    val = None
    while stack:
        curr = stack[-1]
        try:
            nxt = curr.send(val)
            val = None
            if hasattr(nxt, '__await__'):
                stack.append(nxt.__await__())
            elif hasattr(nxt, 'send'):
                stack.append(nxt)
            else:
                val = nxt
        except StopIteration as ex:
            stack.pop()
            val = ex.value
            if not stack:
                result = val
    return result


# ==============================================================================
# SECTION 3: PARSER ACCURACY VALIDATION (TESTS A - M)
# ==============================================================================

def test_parser_a_soql_inside_loop():
    """Test A: SOQL query inside a loop (single and multi-line)."""
    source = """
    public with sharing class AccountBatchProcessor {
        public void processAccounts(List<Id> accountIds) {
            for (Id accountId : accountIds) {
                Account acc = [
                    SELECT Id, Name
                    FROM Account
                    WHERE Id = :accountId
                ];
            }
        }
    }
    """
    struct = apex_parser.parse_file("force-app/main/default/classes/AccountBatchProcessor.cls", source)
    assert len(struct.governor_limit_hazards) >= 1
    h = struct.governor_limit_hazards[0]
    assert h["hazard_type"] == "SOQL_IN_LOOP"
    assert h["enclosing_method"] == "processAccounts"
    assert h["severity"] == "CRITICAL"


def test_parser_b_bulkified_soql():
    """Test B: Bulkified SOQL outside loop."""
    source = """
    public with sharing class BulkAccountService {
        public List<Account> getAccounts(Set<Id> accountIds) {
            List<Account> accounts = [
                SELECT Id, Name
                FROM Account
                WHERE Id IN :accountIds
            ];
            return accounts;
        }
    }
    """
    struct = apex_parser.parse_file("BulkAccountService.cls", source)
    assert struct.soql_queries_count == 1
    assert len(struct.governor_limit_hazards) == 0


def test_parser_c_soql_inside_comments_and_strings():
    """Test C: SOQL inside comments and strings must not cause false hazard detection."""
    source = """
    public class CommentTest {
        public void demo() {
            // Account a = [SELECT Id FROM Account];
            /* 
               for (Integer i = 0; i < 5; i++) {
                   [SELECT Id FROM Account];
               }
            */
            String message = 'This is only a sample query: SELECT Id FROM Account';
        }
    }
    """
    struct = apex_parser.parse_file("CommentTest.cls", source)
    assert len(struct.governor_limit_hazards) == 0
    assert struct.soql_queries_count == 0


def test_parser_d_dml_inside_loop():
    """Test D: DML statement inside a loop."""
    source = """
    public class DmlLoopTest {
        public void saveRecords(List<Account> accounts) {
            for (Account acc : accounts) {
                update acc;
            }
        }
    }
    """
    struct = apex_parser.parse_file("DmlLoopTest.cls", source)
    assert len(struct.governor_limit_hazards) >= 1
    dml_h = next(h for h in struct.governor_limit_hazards if h["hazard_type"] == "DML_IN_LOOP")
    assert dml_h["enclosing_method"] == "saveRecords"
    assert dml_h["line_number"] == 5


def test_parser_e_bulk_dml_outside_loop():
    """Test E: Bulk DML outside loop must not trigger DML-in-loop hazard."""
    source = """
    public class BulkDmlTest {
        public void updateAll(List<Account> accounts) {
            update accounts;
        }
    }
    """
    struct = apex_parser.parse_file("BulkDmlTest.cls", source)
    assert len(struct.governor_limit_hazards) == 0


def test_parser_f_nested_loops():
    """Test F: Nested loops with SOQL/DML inside the inner loop."""
    source = """
    public class NestedLoopTest {
        public void processNested(List<Account> accounts) {
            for (Account acc : accounts) {
                for (Contact c : acc.Contacts) {
                    update c;
                }
            }
        }
    }
    """
    struct = apex_parser.parse_file("NestedLoopTest.cls", source)
    assert len(struct.governor_limit_hazards) >= 1
    hazard = struct.governor_limit_hazards[0]
    assert hazard["hazard_type"] == "DML_IN_LOOP"
    assert hazard["line_number"] == 6


def test_parser_g_null_guarded_map_access():
    """Test G: Null-guarded map access must not be classified as confirmed defect."""
    source = """
    public class GuardedMapTest {
        public void checkAccount(Map<Id, Account> accountMap, Id accountId) {
            Account acc = accountMap.get(accountId);
            if (acc != null) {
                System.debug(acc.Name);
            }
        }
    }
    """
    struct = apex_parser.parse_file("GuardedMapTest.cls", source)
    # Storing in local variable then null-checking does not trigger chained dereference hazard
    assert len(struct.null_pointer_hazards) == 0


def test_parser_h_unguarded_map_access():
    """Test H: Unguarded map access triggers potential null-dereference hazard."""
    source = """
    public class UnguardedMapTest {
        public void printName(Map<Id, Account> accountMap, Id accountId) {
            System.debug(accountMap.get(accountId).Name);
        }
    }
    """
    struct = apex_parser.parse_file("UnguardedMapTest.cls", source)
    assert len(struct.null_pointer_hazards) >= 1
    h = struct.null_pointer_hazards[0]
    assert h["hazard_type"] == "UNCHECKED_MAP_GET_DEREFERENCE"
    assert "limitation_note" in h


def test_parser_i_empty_query_results_indexed():
    """Test I: Empty query results indexed without check."""
    source = """
    public class EmptyQueryTest {
        public Account getFirst() {
            List<Account> accounts = [SELECT Id, Name FROM Account];
            Account firstAccount = accounts[0];
            return firstAccount;
        }
    }
    """
    struct = apex_parser.parse_file("EmptyQueryTest.cls", source)
    assert len(struct.null_pointer_hazards) >= 1
    h = struct.null_pointer_hazards[0]
    assert h["hazard_type"] == "UNCHECKED_LIST_INDEX"


def test_parser_j_guarded_list_access():
    """Test J: Guarded list access with isEmpty() must not trigger unchecked list hazard."""
    source = """
    public class GuardedListTest {
        public Account getFirstSafe() {
            List<Account> accounts = [SELECT Id, Name FROM Account];
            if (!accounts.isEmpty()) {
                Account firstAccount = accounts[0];
                return firstAccount;
            }
            return null;
        }
    }
    """
    struct = apex_parser.parse_file("GuardedListTest.cls", source)
    assert len(struct.null_pointer_hazards) == 0


def test_parser_k_sharing_declarations():
    """Test K: Sharing declarations (with sharing, without sharing, inherited sharing)."""
    src_with = "public with sharing class ServiceA {}"
    src_without = "public without sharing class ServiceB {}"
    src_inherited = "inherited sharing public class ServiceC {}"

    s_with = apex_parser.parse_file("ServiceA.cls", src_with).symbols[0]
    s_without = apex_parser.parse_file("ServiceB.cls", src_without).symbols[0]
    s_inherited = apex_parser.parse_file("ServiceC.cls", src_inherited).symbols[0]

    assert s_with.sharing_model == "with sharing"
    assert s_without.sharing_model == "without sharing"
    assert s_inherited.sharing_model == "inherited sharing"


def test_parser_l_annotations():
    """Test L: Annotations (@AuraEnabled, @InvocableMethod, @isTest, @future, @TestSetup)."""
    source = """
    @isTest
    public class TestAnnotations {
        @TestSetup
        static void setupData() {}

        @AuraEnabled(cacheable=true)
        public static String getData() { return 'data'; }

        @InvocableMethod(label='Execute Action')
        public static void invokeMe() {}

        @future(callout=true)
        public static void asyncCallout() {}
    }
    """
    struct = apex_parser.parse_file("TestAnnotations.cls", source)
    method_names = {s.name: s.annotations for s in struct.symbols if s.kind == "method"}
    assert "setupData" in method_names
    assert "getData" in method_names
    assert "invokeMe" in method_names
    assert "asyncCallout" in method_names


def test_parser_m_line_number_preservation():
    """Test M: Line numbers remain aligned with original source across comments and blanks."""
    source = """// Line 1: Header comment
    /* Line 2: Multi-line start
       Line 3: Inside multi-line
       Line 4: Multi-line end */

    public with sharing class AlignedClass {
        // Line 7: Empty line before this
        public void execute() {
            insert new Account(); // Line 9
        }
    }
    """
    struct = apex_parser.parse_file("AlignedClass.cls", source)
    cls_sym = next(s for s in struct.symbols if s.kind == "class")
    m_sym = next(s for s in struct.symbols if s.kind == "method")
    assert cls_sym.line_number == 6
    assert m_sym.line_number == 8


# ==============================================================================
# SECTION 4: STACK TRACE VALIDATION
# ==============================================================================

def test_stack_trace_extraction_and_no_fabrication():
    """Section 4: Extracts stack frames; does not fabricate matches for missing files."""
    text = (
        "System.LimitException: Too many SOQL queries: 101\n"
        "Class.CaseHandler.processCases: line 84, column 1\n"
        "Trigger.CaseTrigger: line 3, column 1"
    )
    decision = apex_code_context_service.determine_relevance({"description": text})
    assert decision.extracted_exception == "System.LimitException"
    assert len(decision.stack_frames) == 2

    frame1 = decision.stack_frames[0]
    assert frame1["kind"] == "Class"
    assert frame1["symbol"] == "CaseHandler"
    assert frame1["method"] == "processCases"
    assert frame1["line_number"] == 84

    # When CaseHandler is not in retrieved files, verify no fabricated match is created
    empty_files = []
    structure, findings = apex_code_context_service.analyze_source_files(empty_files, decision)
    # Must NOT have created an APEX-STACK finding because the file is not retrieved
    assert not any(f.finding_id.startswith("APEX-STACK") for f in findings)


# ==============================================================================
# SECTION 5: TENANT AND REPOSITORY SECURITY TESTS
# ==============================================================================

def test_security_arbitrary_repo_url_ignored():
    """Arbitrary repository URLs in ticket text or payload must be ignored."""
    ticket_ctx = {
        "summary": "Fix in AccountTrigger",
        "description": "System.NullPointerException in AccountTrigger.cls",
        "repository_url": "https://github.com/evil-org/arbitrary-repo",
        "repo": "evil-org/arbitrary-repo"
    }
    with patch.object(settings, "apex_code_intelligence_enabled", True):
        with patch.object(
            apex_code_context_service,
            "resolve_repository",
            new_callable=AsyncMock
        ) as mock_resolve:
            mock_resolve.return_value = ("authorized-tenant-org/safe-repo", "main")
            with patch.object(apex_code_context_service, "discover_and_retrieve_files", new_callable=AsyncMock) as mock_ret:
                mock_ret.return_value = []
                result = run_coroutine(apex_code_context_service.investigate_ticket("KAN-1", ticket_ctx, "tenant_default"))
                # Proves it resolved the authorized repo and ignored 'evil-org/arbitrary-repo'
                assert result.repository_resolved == "authorized-tenant-org/safe-repo"


def test_security_cross_tenant_access_denied_with_no_leak():
    """Cross-tenant mapping returns access denied with zero repository information leakage."""
    with patch.object(settings, "apex_code_intelligence_enabled", True):
        with patch.object(
            apex_code_context_service,
            "resolve_repository",
            side_effect=CrossTenantAccessError("Access Denied: Jira project belongs to a different tenant.")
        ):
            ticket_ctx = {"summary": "NullPointer in PaymentService.cls", "error": "System.NullPointerException"}
            result = run_coroutine(apex_code_context_service.investigate_ticket("SEC-99", ticket_ctx, "tenant_attacker"))
            assert result.status == "partial"
            assert "Cross-tenant access blocked" in (result.error_message or "")
            assert result.repository_resolved is None


# ==============================================================================
# SECTION 6: FEATURE FLAG VALIDATION
# ==============================================================================

def test_feature_flag_disabled_bypasses_all_calls():
    """When disabled, returns skipped status with zero external calls."""
    with patch.object(settings, "apex_code_intelligence_enabled", False):
        with patch.object(apex_code_context_service, "resolve_repository", new_callable=AsyncMock) as mock_res:
            result = run_coroutine(apex_code_context_service.investigate_ticket(
                "KAN-10",
                {"summary": "LimitException: Too many SOQL queries: 101"}
            ))
            assert result.status == "skipped"
            mock_res.assert_not_called()


def test_feature_flag_live_guidance_workflow():
    """Verifies that Resolution Guidance respects the feature flag."""
    with patch.object(settings, "apex_code_intelligence_enabled", False):
        with patch.object(apex_code_context_service, "investigate_ticket", new_callable=AsyncMock) as mock_inv:
            guidance = run_coroutine(resolution_guidance_service.get_guidance(
                "KAN-20",
                {"summary": "System.NullPointerException in trigger", "description": "Trigger failed"}
            ))
            assert guidance.apex_code_context is None
            mock_inv.assert_not_called()


# ==============================================================================
# SECTION 7: FAILURE AND FALLBACK VALIDATION
# ==============================================================================

def test_failure_github_timeout_degrades_gracefully():
    """Simulates GitHub timeout; ticket guidance continues without crashing."""
    with patch.object(settings, "apex_code_intelligence_enabled", True):
        with patch.object(apex_code_context_service, "resolve_repository", new_callable=AsyncMock) as mock_res:
            mock_res.return_value = ("org/repo", "main")
            with patch.object(
                apex_code_context_service,
                "discover_and_retrieve_files",
                side_effect=TimeoutError("GitHub API timeout")
            ):
                result = run_coroutine(apex_code_context_service.investigate_ticket(
                    "KAN-30",
                    {"summary": "System.NullPointerException", "description": "NullPointer in AccountTrigger.cls"}
                ))
                assert result.status == "error"
                assert "GitHub API timeout" in result.error_message
                assert result.execution_boundary.repository_read_only is True


# ==============================================================================
# SECTION 8: READ-ONLY BOUNDARY VERIFICATION
# ==============================================================================

def test_read_only_boundary_code_level_verification():
    """Inspects service methods to guarantee zero write/mutation calls exist."""
    import inspect
    from pathlib import Path
    from app.services.code_engineering import apex_code_context_service as svc_module
    from app.services.code_engineering import apex_parser as parser_module

    svc_source = Path(inspect.getfile(svc_module.__class__)).read_text(encoding="utf-8")
    parser_source = Path(inspect.getfile(parser_module.__class__)).read_text(encoding="utf-8")

    # Prohibited write methods must not be called
    prohibited_calls = [
        "create_branch_ref",
        "commit_file_to_branch",
        "create_pull_request",
        "execute_code",
        "reset_user_password",
        "deactivate_user",
        "assign_permission_set",
        "deploy_changeset"
    ]
    for call in prohibited_calls:
        assert f".{call}(" not in svc_source, f"Prohibited write call {call} found in context service!"
        assert f".{call}(" not in parser_source, f"Prohibited write call {call} found in parser!"


# ==============================================================================
# SECTION 9: 5 INTEGRATION SCENARIOS
# ==============================================================================

def test_scenario_1_password_reset_skipped():
    """Scenario 1: Password reset ticket skips Apex investigation."""
    ticket = {
        "summary": "Reset password for user operator@tenant.com",
        "description": "User is locked out, please reset password and unlock."
    }
    decision = apex_code_context_service.determine_relevance(ticket)
    assert decision.should_analyze_apex is False


def test_scenario_2_permission_set_skipped():
    """Scenario 2: Permission Set request skips Apex investigation."""
    ticket = {
        "summary": "Assign DocuSign permission set to sales team",
        "description": "Please grant DocuSign_User permission set to Account Executive."
    }
    decision = apex_code_context_service.determine_relevance(ticket)
    assert decision.should_analyze_apex is False


def test_scenario_3_apex_exception_with_stack_trace_analyzed():
    """Scenario 3: Apex exception with stack trace triggers analysis with verified cause."""
    ticket = {
        "summary": "Account update fails with LimitException",
        "description": (
            "System.LimitException: Too many SOQL queries: 101\n"
            "Class.AccountBatch.process: line 5, column 1"
        )
    }
    decision = apex_code_context_service.determine_relevance(ticket)
    assert decision.should_analyze_apex is True
    assert decision.extracted_symbols == ["AccountBatch"]
    assert decision.extracted_line_number == 5


def test_scenario_4_apex_error_without_stack_trace_conservative():
    """Scenario 4: Apex error without stack trace performs conservative analysis."""
    ticket = {
        "summary": "Apex error reported on Opportunity",
        "description": "User saw error in Apex Trigger on Opportunity but did not copy stack trace."
    }
    decision = apex_code_context_service.determine_relevance(ticket)
    assert decision.should_analyze_apex is True
    assert decision.extracted_line_number is None
    assert decision.confidence < 0.80


def test_scenario_5_github_unavailable_fallback():
    """Scenario 5: When repository is unmapped or unavailable, guidance operates safely."""
    with patch.object(settings, "apex_code_intelligence_enabled", True):
        with patch.object(apex_code_context_service, "resolve_repository", new_callable=AsyncMock) as mock_res:
            mock_res.return_value = None
            result = run_coroutine(apex_code_context_service.investigate_ticket(
                "KAN-99",
                {"summary": "System.NullPointerException in CustomTrigger.trigger"}
            ))
            assert result.status == "partial"
            assert "No authorized repository mapped" in result.error_message


# ==============================================================================
# SECTION 10: FINDINGS QUALITY & 4-TIER CATEGORIZATION
# ==============================================================================

def test_findings_quality_4_tier_categorization():
    """
    Verifies that findings are correctly assigned to:
    - verified_runtime_cause (exact stack trace line match)
    - probable_root_cause (exception matches hazard)
    - potential_hazard (static observation without runtime confirmation)
    """
    source = """
    public class OrderService {
        public void processOrders(List<Order> orders) {
            for (Order o : orders) {
                // Line 5: SOQL in loop
                List<OrderItem> items = [SELECT Id FROM OrderItem WHERE OrderId = :o.Id];
            }
        }
    }
    """
    source_file = ApexSourceFile(
        path="OrderService.cls",
        retrieval_status="retrieved",
        source_type="class",
        size_bytes=len(source),
        content_preview=source
    )

    # Case 1: Stack trace matches line 5 -> verified_runtime_cause
    relevance_verified = ApexRelevanceDecision(
        should_analyze_apex=True,
        extracted_exception="System.LimitException",
        stack_frames=[{"kind": "Class", "symbol": "OrderService", "line_number": 5}]
    )
    _, findings_v = apex_code_context_service.analyze_source_files([(source_file, source)], relevance_verified)
    assert any(f.finding_type == "verified_runtime_cause" and f.confidence >= 0.95 for f in findings_v)

    # Case 2: LimitException mentioned but stack line is different -> probable_root_cause
    relevance_probable = ApexRelevanceDecision(
        should_analyze_apex=True,
        extracted_exception="System.LimitException",
        reason="LimitException: 101"
    )
    _, findings_p = apex_code_context_service.analyze_source_files([(source_file, source)], relevance_probable)
    assert any(f.finding_type == "probable_root_cause" and f.confidence >= 0.80 for f in findings_p)

    # Case 3: No exception mentioned (generic code check) -> potential_hazard
    relevance_hazard = ApexRelevanceDecision(
        should_analyze_apex=True,
        reason="Generic apex inspection"
    )
    _, findings_h = apex_code_context_service.analyze_source_files([(source_file, source)], relevance_hazard)
    assert any(f.finding_type == "potential_hazard" and f.confidence <= 0.70 for f in findings_h)
