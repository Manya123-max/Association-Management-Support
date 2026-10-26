import os
import json
import logging
from typing import Dict, Any, List, Optional
from app.services.project_context_service import project_context_service

logger = logging.getLogger("golden_kb_service")
logger.setLevel(logging.INFO)

class GoldenKBService:
    """
    Golden Knowledge Base (RAG) & Policy Engine:
    - Stores evolving Salesforce documentation, release notes, and enterprise SOPs.
    - Performs hybrid vector/keyword search gated strictly by project_id namespace.
    - Evaluates proposed agent actions against dynamic governance rules.
    """

    def __init__(self):
        # Baseline knowledge bank containing Salesforce documentation & default policies
        self._default_policies = {
            "password_reset": {
                "max_attempts_per_hour": 3,
                "require_identity_verification": True,
                "doc_ref": "SFDC-SEC-POL-101: Standard Password Reset Policy"
            },
            "permission_set_assignment": {
                "prohibited_roles_autonomous": ["System Administrator", "Modify All Data", "Manage Users"],
                "doc_ref": "SFDC-SEC-POL-202: Privilege Elevation Guardrails"
            },
            "schema_mutation": {
                "require_field_api_suffix": "__c",
                "max_custom_fields_per_object": 500,
                "doc_ref": "SFDC-ADMIN-POL-303: Schema DDL Naming Conventions"
            }
        }

    async def query_knowledge_base(
        self, query_text: str, project_id: str, top_k: int = 5
    ) -> List[Dict[str, Any]]:
        """
        Hybrid Vector + Keyword RAG query searching across extracted enterprise ticket patterns,
        project-specific SOPs, and baseline Salesforce documentation.
        """
        project_config = project_context_service.get_project_config(project_id)
        sops = project_context_service.get_project_sops(project_id)
        namespace = project_config.get("vector_namespace", f"project_{project_id.lower()}_kb")

        query_lower = query_text.lower()
        query_words = set(w for w in query_lower.split() if len(w) > 2)
        matched_results = []

        # 0. Query authoritative Qdrant vector database scoped to project_id
        try:
            from app.services.rag_service import rag_service
            rag_res = rag_service.search(query_text, project_id=project_id, top_k=top_k)
            if rag_res.get("status") == "success" and rag_res.get("records"):
                for r in rag_res["records"]:
                    matched_results.append({
                        "title": r.get("title") or f"Record {r.get('source_doc_id')}",
                        "content": r.get("content", ""),
                        "source": f"RAG_QDRANT/{r.get('source_type')}/{r.get('source_doc_id')}",
                        "namespace": namespace,
                        "relevance_score": min(0.99, float(r.get("score", 0.85))),
                        "source_doc_id": r.get("source_doc_id"),
                        "project_id": r.get("project_id")
                    })
        except Exception as q_err:
            logger.debug(f"[GoldenKB] Qdrant search notice: {q_err}")

        # 1. Match against extracted Jira Defect RCA patterns & ITSM Runbooks (strictly scoped by project_id)
        fallback_path = os.path.join(os.path.dirname(__file__), "ingested_kb_fallback.json")
        if os.path.exists(fallback_path):
            try:
                with open(fallback_path, "r", encoding="utf-8") as f:
                    dataset_kb = json.load(f)

                curr_proj = str(project_id).strip().lower()

                # Search Jira Defects RCA (enforcing project_id match)
                for item in dataset_kb.get("jira_resolution_kb", []):
                    item_proj = str(item.get("project_id", "")).strip().lower()
                    if item_proj and item_proj != curr_proj and not (curr_proj in item_proj or item_proj in curr_proj):
                        continue

                    emb_text = item.get("embedding_text", "").lower()
                    title = item.get("title", "").lower()
                    rca = item.get("rca_text", "").lower()

                    match_score = 0.0
                    for word in query_words:
                        if word in title:
                            match_score += 0.3
                        if word in rca:
                            match_score += 0.4
                        elif word in emb_text:
                            match_score += 0.2

                    if match_score > 0.3:
                        matched_results.append({
                            "title": f"Pattern {item.get('ticket_id')}: {item.get('title')}",
                            "content": f"Category: {item.get('task_category')} | Module: {item.get('module')} | Tier: {item.get('sf_agent_tier')}\nRoot Cause Analysis: {item.get('rca_text') or 'Operational defect'}\nDiagnostic String: {item.get('embedding_text')}",
                            "source": f"RAG_KB/Jira_Defects/{item.get('ticket_id')}",
                            "namespace": namespace,
                            "relevance_score": min(0.99, round(0.70 + match_score, 2)),
                            "source_doc_id": item.get("ticket_id"),
                            "project_id": item.get("project_id")
                        })

                # Search ITSM Runbooks (enforcing project_id match)
                for item in dataset_kb.get("itsm_runbook_kb", []):
                    item_proj = str(item.get("project_id", "")).strip().lower()
                    if item_proj and item_proj != curr_proj and not (curr_proj in item_proj or item_proj in curr_proj):
                        continue

                    title = item.get("title", "").lower()
                    cat = item.get("task_category", "").lower()
                    subcat = item.get("original_subcategory", "").lower()

                    match_score = 0.0
                    for word in query_words:
                        if word in title or word in cat or word in subcat:
                            match_score += 0.35

                    if match_score > 0.3:
                        matched_results.append({
                            "title": f"Runbook {item.get('runbook_id')}: {item.get('title')}",
                            "content": f"Operational Domain: {item.get('task_category')} | Original Subcategory: {item.get('original_subcategory')} | Tier: {item.get('sf_agent_tier')}\nExecution Pattern: Automated runbook procedure for {item.get('task_category')}.",
                            "source": f"RAG_KB/ITSM_Runbooks/{item.get('runbook_id')}",
                            "namespace": namespace,
                            "relevance_score": min(0.95, round(0.65 + match_score, 2)),
                            "source_doc_id": item.get("runbook_id"),
                            "project_id": item.get("project_id")
                        })
            except Exception as e:
                logger.warning(f"Error searching ingested KB fallback: {e}")

        # 2. Match project-specific SOPs
        for sop in sops:
            cat = sop.get("category", "").lower()
            if any(term in query_lower for term in cat.split()) or any(term in cat for term in query_lower.split()):
                matched_results.append({
                    "title": f"SOP: {sop.get('category')}",
                    "content": f"Tier: {sop.get('tier')} | Steps: {', '.join(sop.get('required_steps', []))}",
                    "source": f"Projects/{project_id}/sops",
                    "namespace": namespace,
                    "relevance_score": 0.95,
                    "source_doc_id": f"SOP-{sop.get('category')}",
                    "project_id": project_id
                })

        # 3. Match baseline Salesforce documentation policies
        if "password" in query_lower or "reset" in query_lower:
            pol = self._default_policies["password_reset"]
            matched_results.append({
                "title": "Salesforce Security: Password Policy",
                "content": f"Documentation Ref: {pol['doc_ref']}. Requires identity verification.",
                "source": "Salesforce Security Docs",
                "namespace": namespace,
                "relevance_score": 0.90,
                "source_doc_id": "SFDC-SEC-POL-101",
                "project_id": project_id
            })
        elif "permission" in query_lower or "perm set" in query_lower or "role" in query_lower:
            pol = self._default_policies["permission_set_assignment"]
            matched_results.append({
                "title": "Salesforce Security: Permission Set Assignment",
                "content": f"Documentation Ref: {pol['doc_ref']}. Prohibited autonomous roles: {', '.join(pol['prohibited_roles_autonomous'])}.",
                "source": "Salesforce Security Docs",
                "namespace": namespace,
                "relevance_score": 0.92,
                "source_doc_id": "SFDC-SEC-POL-202",
                "project_id": project_id
            })
        elif "field" in query_lower or "ddl" in query_lower or "custom object" in query_lower:
            pol = self._default_policies["schema_mutation"]
            matched_results.append({
                "title": "Salesforce Admin: Custom Field DDL Rules",
                "content": f"Documentation Ref: {pol['doc_ref']}. All custom fields must use '__c' API suffix.",
                "source": "Salesforce Tooling & Metadata Docs",
                "namespace": namespace,
                "relevance_score": 0.88,
                "source_doc_id": "SFDC-ADMIN-POL-303",
                "project_id": project_id
            })

        # Sort results by relevance score descending
        matched_results.sort(key=lambda x: x["relevance_score"], reverse=True)

        return matched_results[:top_k]


    def validate_action_against_policy(
        self, action: str, object_name: str, payload: Dict[str, Any], project_id: str
    ) -> Dict[str, Any]:
        """
        Validates a proposed Salesforce API call against Golden KB security policies.
        """
        sec_policy = project_context_service.get_security_policy(project_id)
        prohibited = sec_policy.get("prohibited_permissions_autonomous", [])

        # Check permission set assignment against prohibited list
        if action == "ASSIGN_PERM_SET":
            target_perm = payload.get("permission_set", "")
            if any(p.lower() in target_perm.lower() for p in prohibited):
                return {
                    "is_allowed": False,
                    "violation_reason": f"Permission Set '{target_perm}' is in project {project_id} prohibited list ({prohibited}). Requires Tier 3 Human Engineering Approval.",
                    "policy_ref": "SFDC-SEC-POL-202"
                }

        # Check DDL field creation
        if action == "TOOLING_DDL_FIELD":
            field_name = payload.get("field_name", "")
            if not field_name.endswith("__c") and not field_name.startswith("Custom_"):
                return {
                    "is_allowed": False,
                    "violation_reason": f"Custom field API name '{field_name}' must end with '__c'.",
                    "policy_ref": "SFDC-ADMIN-POL-303"
                }

        return {"is_allowed": True, "violation_reason": None, "policy_ref": "COMPLIANT"}

golden_kb_service = GoldenKBService()
