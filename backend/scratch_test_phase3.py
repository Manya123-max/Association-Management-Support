import asyncio
from app.services.kb.golden_kb_service import golden_kb_service
from app.services.jira_step_extractor import jira_step_extractor

async def test_phase3():
    print("=== Testing Phase 3: Golden KB RAG & Jira Step Extractor ===")

    # 1. Test Golden KB RAG Query
    kb_results = await golden_kb_service.query_knowledge_base("password reset requirements", project_id="Project_Alpha")
    print(f"RAG Match Count: {len(kb_results)}")
    for r in kb_results:
        print(f"  - Title: {r['title']} | Namespace: {r['namespace']}")

    # 2. Test Policy Guardrail Validation
    val_allowed = golden_kb_service.validate_action_against_policy("ASSIGN_PERM_SET", "PermissionSetAssignment", {"permission_set": "Sales_Manager"}, "Project_Alpha")
    print(f"Allowed PermSet Test: Is Allowed={val_allowed['is_allowed']}")

    val_prohibited = golden_kb_service.validate_action_against_policy("ASSIGN_PERM_SET", "PermissionSetAssignment", {"permission_set": "Modify All Data"}, "Project_Alpha")
    print(f"Prohibited PermSet Test: Is Allowed={val_prohibited['is_allowed']} | Violation: {val_prohibited['violation_reason']}")

    # 3. Test Jira Entity & Step Extraction
    jira_text = """
    Please resolve issue for user 0058b0000019123AAA (jdoe@company.com).
    Record Account ID is 0018b0000099456BBB.
    Target field is Discount_Rate__c.

    Steps to resolve:
    1. Reset password for user jdoe@company.com
    2. Assign permission set 'Sales_Manager' to user
    3. Create new Account record for Enterprise Client
    """
    
    extracted = jira_step_extractor.extract_steps_and_hints({"summary": "User resolution", "description": jira_text}, project_id="Project_Alpha")
    print(f"\nExtracted Entities:")
    print(f"  - SFDC IDs: {extracted.entities.salesforce_ids} -> {extracted.entities.id_type_map}")
    print(f"  - Custom Fields: {extracted.entities.custom_fields}")
    print(f"  - Emails: {extracted.entities.user_emails}")

    print(f"\nParsed Explicit Steps ({len(extracted.parsed_steps)} Steps Found):")
    for s in extracted.parsed_steps:
        print(f"  Step {s.step_number}: {s.inferred_action} on {s.target_object} | Compliant: {s.is_policy_compliant}")

if __name__ == "__main__":
    asyncio.run(test_phase3())
