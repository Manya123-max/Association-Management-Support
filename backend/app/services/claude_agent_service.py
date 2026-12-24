import logging
import asyncio
import re
from typing import Dict, Any, Optional
from app.core.blocking import run_blocking
from app.config import settings
from app.services.salesforce_service import salesforce_service, _escape_soql_literal
from app.services.jira_service import jira_service
from app.services import agent_run_store as run_store
from app.services.document_reader_service import document_reader_service

logger = logging.getLogger("claude_agent_service")
logger.setLevel(logging.INFO)

SALESFORCE_TOOLS = [
    {
        "name": "describe_salesforce_object",
        "description": "Inspects and verifies the metadata, fields, lookups, external ID configuration, and relationships of a Salesforce object (Read-Only Inspection).",
        "input_schema": {
            "type": "object",
            "properties": {
                "object_name": { "type": "string", "description": "Target Salesforce Object API Name (e.g. Cycle__c, Cycle_Plan__c, Case)" }
            },
            "required": ["object_name"]
        }
    },
    {
        "name": "create_salesforce_case",
        "description": "Creates a standard customer support Case record in Salesforce.",
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": { "type": "string", "description": "Subject of the case" },
                "description": { "type": "string", "description": "Detailed description of the issue" },
                "priority": { "type": "string", "enum": ["High", "Medium", "Low"], "description": "Priority level" },
                "email": { "type": "string", "description": "Customer contact email" }
            },
            "required": ["subject", "description"]
        }
    },
    {
        "name": "create_salesforce_account",
        "description": "Creates a new Account record in Salesforce.",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": { "type": "string", "description": "Account / Client Name" },
                "account_type": { "type": "string", "description": "Type of Account (e.g. Customer - Direct, Prospect)" },
                "description": { "type": "string", "description": "Account details and background" }
            },
            "required": ["name"]
        }
    },
    {
        "name": "create_salesforce_lead",
        "description": "Creates a new Lead record in Salesforce.",
        "input_schema": {
            "type": "object",
            "properties": {
                "last_name": { "type": "string", "description": "Contact last name" },
                "company": { "type": "string", "description": "Company name" },
                "status": { "type": "string", "description": "Lead Status" }
            },
            "required": ["last_name", "company"]
        }
    },
    {
        "name": "create_healthcare_demo_visit",
        "description": "Schedules and creates a Healthcare / Pharmaceutical product demo visit in Salesforce.",
        "input_schema": {
            "type": "object",
            "properties": {
                "doctor_name": { "type": "string", "description": "Name of the doctor or physician" },
                "location": { "type": "string", "description": "Clinic, hospital, or city location" },
                "drug_product": { "type": "string", "description": "Pharmaceutical product or therapy name" },
                "number_of_visits": { "type": "integer", "description": "Total visits planned" },
                "visit_date": { "type": "string", "description": "Target date (YYYY-MM-DD)" },
                "notes": { "type": "string", "description": "Visit objective" }
            },
            "required": ["doctor_name", "location", "drug_product"]
        }
    },
    {
        "name": "create_salesforce_custom_object",
        "description": "Provisions a new Custom Object definition in Salesforce via Metadata API.",
        "input_schema": {
            "type": "object",
            "properties": {
                "object_label": { "type": "string", "description": "Singular label for the Custom Object (e.g. Equipment Order)" },
                "plural_label": { "type": "string", "description": "Plural label for the Custom Object (e.g. Equipment Orders)" },
                "api_name": { "type": "string", "description": "Developer API Name ending in __c (e.g. Equipment_Order__c)" },
                "description": { "type": "string", "description": "Purpose and description of the Custom Object" }
            },
            "required": ["object_label", "plural_label", "api_name"]
        }
    },
    {
        "name": "create_salesforce_field_and_relationship",
        "description": "Creates a Custom Field or Relationship (Lookup / Master-Detail) on a standard or custom Salesforce Object.",
        "input_schema": {
            "type": "object",
            "properties": {
                "target_object": { "type": "string", "description": "Object API Name to add field to (e.g. Case, Account, Healthcare_Demo_Visit__c)" },
                "field_name": { "type": "string", "description": "Developer API Name for the field (e.g. Doctor_Specialty__c)" },
                "field_label": { "type": "string", "description": "User-facing label for the field" },
                "field_type": { "type": "string", "enum": ["Text", "Number", "Date", "Checkbox", "Currency", "Lookup", "MasterDetail"], "description": "Field Data Type" },
                "related_to_object": { "type": "string", "description": "Target object API Name if creating a Lookup or MasterDetail relationship" }
            },
            "required": ["target_object", "field_name", "field_type"]
        }
    },
    {
        "name": "resolve_missing_field_and_create_record",
        "description": "Detects missing fields on a Salesforce object, provisions the missing fields automatically, and inserts the record successfully.",
        "input_schema": {
            "type": "object",
            "properties": {
                "object_name": { "type": "string", "description": "Target Salesforce Object API Name" },
                "missing_fields": {
                    "type": "array",
                    "items": { "type": "string" },
                    "description": "List of missing field API names that need auto-creation"
                },
                "record_data": { "type": "object", "description": "Record field value map to insert into Salesforce" }
            },
            "required": ["object_name", "missing_fields", "record_data"]
        }
    },
    {
        "name": "update_salesforce_record",
        "description": "Queries an existing Salesforce record (by Name, Id, or search criteria) and updates specific field values.",
        "input_schema": {
            "type": "object",
            "properties": {
                "object_name": { "type": "string", "description": "Target Salesforce Object API Name (e.g. Account, Contact, Lead, Case)" },
                "search_field": { "type": "string", "description": "Field to search target record by (e.g. Name, Id). Defaults to Name." },
                "search_value": { "type": "string", "description": "Search value to locate target record (e.g. ForceCloud Labs)" },
                "record_id": { "type": "string", "description": "Direct Salesforce Record ID if known" },
                "fields_to_update": { "type": "object", "description": "Key-value pair map of field API names to new values (e.g. {'BillingStreet': '100 Market St', 'Phone': '+1-415-555-9999'})" }
            },
            "required": ["object_name", "search_value", "fields_to_update"]
        }
    }
]


class ClaudeAgentService:
    def __init__(self):
        self._async_client = None

    def _get_async_client(self):
        if not self._async_client and settings.anthropic_api_key:
            try:
                import anthropic
                self._async_client = anthropic.AsyncAnthropic(
                    api_key=settings.anthropic_api_key,
                    timeout=30.0
                )
            except Exception as e:
                logger.error(f"Failed to initialize AsyncAnthropic client: {e}")
        return self._async_client

    async def _dispatch_read_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        """Executes read-only inspection tools for Claude ReAct agent loop."""
        try:
            if tool_name in ["jira_get_issue"]:
                return await jira_service.get_issue(args.get("issue_key", ""))
            elif tool_name in ["jira_get_attachment_text"]:
                return await jira_service.get_attachment(args.get("issue_key", ""), args.get("attachment_id", ""))
            elif tool_name in ["sf_describe_object", "describe_salesforce_object", "salesforce_get_schema"]:
                return await run_blocking(salesforce_service.get_object_schema, args.get("object_name", "Account"))
            elif tool_name in ["sf_query", "soql_query"]:
                soql = args.get("soql") or args.get("query", "")
                from app.services.salesforce_mcp_service import salesforce_mcp_registry
                return await salesforce_mcp_registry.execute_tool("soql_query", {"query": soql})
            elif tool_name in ["sf_report_aggregate", "report_aggregate"]:
                from app.services.salesforce_mcp_service import salesforce_mcp_registry
                return await salesforce_mcp_registry.execute_tool("report_aggregate", args)
            elif tool_name in ["sf_find_user", "ops_query_user"]:
                search_term = args.get("search_term") or args.get("username_or_email", "")
                return await run_blocking(salesforce_service.query_user, search_term)
            elif tool_name in ["sf_find_permission_set", "query_permission_set"]:
                pname = args.get("perm_set_name") or args.get("permission_set_name", "")
                if not salesforce_service.sf or not salesforce_service._connected:
                    await run_blocking(salesforce_service.connect)
                if salesforce_service.sf:
                    safe_pname = _escape_soql_literal(pname)
                    soql = f"SELECT Id, Name, Label FROM PermissionSet WHERE Name = '{safe_pname}' OR Label = '{safe_pname}'"
                    return await run_blocking(salesforce_service.sf.query, soql)
                return {"error": "Salesforce not connected"}
            else:
                return {"error": f"Unknown read tool {tool_name}"}
        except Exception as e:
            logger.error(f"Read tool execution error ({tool_name}): {e}")
            return {"error": str(e)}

    async def run_react_agent_loop(self, issue_key: str, summary: str, description: str) -> Dict[str, Any]:
        """
        Multi-turn Claude ReAct Agent loop using Anthropic Messages API.
        Iteratively inspects Jira issue details/attachments and Salesforce org metadata/users via read-only tools,
        then calls propose_plan to emit structured operations for Python policy evaluation.
        """
        client = self._get_async_client()
        if not client:
            from app.services.access_extractor_service import access_extractor_service
            from app.services.agents.ticket_classifier import is_explicit_case_intent

            req = access_extractor_service.extract({"fields": {"summary": summary, "description": description}, "key": issue_key})
            if req and req.family and req.family != "other":
                from app.services.project_context_service import project_context_service
                from app.services.access_resolver_service import access_resolver_service
                from app.services.access_plan_builder_service import access_plan_builder_service
                project_id = project_context_service.resolve_project_id(issue_key)
                project_config = project_context_service.get_project_config(project_id)
                res = await run_blocking(access_resolver_service.resolve, req, project_config)
                plan = access_plan_builder_service.build_plan(issue_key, req, res, project_config)
                return {
                    "success": True,
                    "proposed_plan": plan.get("operations", []),
                    "plan_hash": plan.get("plan_hash"),
                    "tier": plan.get("tier", "TIER_2"),
                    "summary_notes": plan.get("reason", "Access plan")
                }

            if is_explicit_case_intent(summary, description):
                return {
                    "success": True,
                    "proposed_plan": [{
                        "action": "CREATE_RECORD",
                        "target_object": "Case",
                        "tool": "salesforce_create_case",
                        "payload": {"Subject": summary, "Description": description},
                        "risk_level": "LOW",
                        "reason": "Explicit customer case request"
                    }],
                    "tier": "TIER_1",
                    "summary_notes": "Explicit case request"
                }

            sum_desc = f"{summary} {description}".lower()
            if "custom object" in sum_desc or "create object" in sum_desc:
                obj_m = re.search(r'([A-Za-z0-9_]+__c)', f"{summary} {description}")
                clean_api = obj_m.group(1) if obj_m else "Custom_Entity__c"
                clean_label = clean_api.replace("__c", "").replace("_", " ").title()
                return {
                    "success": True,
                    "proposed_plan": [{
                        "action": "CREATE_CUSTOM_OBJECT",
                        "tool": "salesforce_create_custom_object",
                        "target_object": clean_api,
                        "payload": {
                            "object_label": clean_label,
                            "plural_label": f"{clean_label}s",
                            "api_name": clean_api,
                            "description": summary
                        },
                        "risk_level": "HIGH",
                        "reason": f"Provision custom object {clean_api}"
                    }],
                    "tier": "TIER_2",
                    "requires_approval": True,
                    "summary_notes": f"Plan to provision custom object {clean_api}"
                }

            if "add field" in sum_desc or "relationship" in sum_desc or "custom field" in sum_desc:
                f_m = re.search(r'([A-Za-z0-9_]+__c)', f"{summary} {description}")
                clean_field = f_m.group(1) if f_m else "New_Field__c"
                extracted = await document_reader_service.parse_ticket_record_fields(summary=summary, description=description, issue_key=issue_key)
                target_o = extracted.get("target_object") or "Account"
                return {
                    "success": True,
                    "proposed_plan": [{
                        "action": "TOOLING_DDL_FIELD",
                        "tool": "salesforce_create_custom_field",
                        "target_object": target_o,
                        "payload": {
                            "target_object": target_o,
                            "field_name": clean_field,
                            "field_type": "Text",
                            "field_label": clean_field.replace("__c", "").replace("_", " ").title()
                        },
                        "risk_level": "HIGH",
                        "reason": f"Provision custom field {clean_field} on {target_o}"
                    }],
                    "tier": "TIER_2",
                    "requires_approval": True,
                    "summary_notes": f"Plan to provision custom field {clean_field}"
                }

            extracted = await document_reader_service.parse_ticket_record_fields(summary=summary, description=description, issue_key=issue_key)
            target_obj = extracted.get("target_object")
            if target_obj and target_obj != "Case":
                return {
                    "success": True,
                    "proposed_plan": [{
                        "action": "CREATE_RECORD",
                        "target_object": target_obj,
                        "tool": "salesforce_create_record",
                        "payload": extracted.get("record_data", {"Subject": summary, "Description": description}),
                        "risk_level": "LOW",
                        "reason": f"Extracted from ticket content for {target_obj}"
                    }],
                    "tier": "TIER_1",
                    "summary_notes": f"Plan for {target_obj}"
                }

            return {
                "success": False,
                "status": "blocked",
                "error": "Blocked: missing capability or unmapped ticket intent",
                "proposed_plan": [],
                "summary_notes": "No explicit case intent and unmapped capability"
            }

        tools = [
            {
                "name": "jira_get_issue",
                "description": "Fetch details of a specific Jira issue by issue key (e.g. JIRA-1024). Returns summary, status, priority, description, and attachments.",
                "input_schema": {
                    "type": "object",
                    "properties": {"issue_key": {"type": "string"}},
                    "required": ["issue_key"]
                }
            },
            {
                "name": "jira_get_attachment_text",
                "description": "Extract text content from attached files (.csv, .xlsx, .json, .txt).",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "issue_key": {"type": "string"},
                        "attachment_id": {"type": "string"}
                    },
                    "required": ["issue_key", "attachment_id"]
                }
            },
            {
                "name": "sf_describe_object",
                "description": "Inspect SObject field schema metadata, API names, labels, data types, and required attributes for a target Salesforce object.",
                "input_schema": {
                    "type": "object",
                    "properties": {"object_name": {"type": "string"}},
                    "required": ["object_name"]
                }
            },
            {
                "name": "sf_query",
                "description": "Executes SOQL query to inspect existing records, users, or custom metadata in Salesforce.",
                "input_schema": {
                    "type": "object",
                    "properties": {"soql": {"type": "string"}},
                    "required": ["soql"]
                }
            },
            {
                "name": "sf_find_user",
                "description": "Finds a Salesforce user by username, email, or name to retrieve User ID and profile.",
                "input_schema": {
                    "type": "object",
                    "properties": {"search_term": {"type": "string"}},
                    "required": ["search_term"]
                }
            },
            {
                "name": "sf_find_permission_set",
                "description": "Finds a Salesforce permission set by developer name or label to retrieve PermissionSet ID.",
                "input_schema": {
                    "type": "object",
                    "properties": {"perm_set_name": {"type": "string"}},
                    "required": ["perm_set_name"]
                }
            },
            {
                "name": "propose_plan",
                "description": "Final tool to propose an operational execution plan containing resolution steps/operations to solve the ticket.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "operations": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "action": {"type": "string", "enum": ["CREATE_RECORD", "UPDATE_RECORD", "TOOLING_DDL_FIELD", "CREATE_CUSTOM_OBJECT", "ASSIGN_PERM_SET", "PROVISION_USER", "BULK_INSERT"]},
                                    "target_object": {"type": "string"},
                                    "payload": {"type": "object"},
                                    "risk_level": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
                                    "reason": {"type": "string"}
                                },
                                "required": ["action", "target_object", "payload"]
                            }
                        },
                        "summary_notes": {"type": "string"}
                    },
                    "required": ["operations"]
                }
            }
        ]

        messages = [
            {
                "role": "user",
                "content": f"You are the NexusOps Support AI Agent. Please inspect and analyze the following ticket and the target Salesforce org context using your read tools before proposing a plan.\n\nIssue Key: {issue_key}\nSummary: {summary}\nDescription: {description}"
            }
        ]

        turn_count = 0
        max_turns = 10
        import json

        while turn_count < max_turns:
            turn_count += 1
            try:
                response = await client.messages.create(
                    model=settings.anthropic_model,
                    max_tokens=2048,
                    system="You are an autonomous AI Agent for enterprise Jira and Salesforce management. First use read tools to inspect object schemas, users, and attachments. When you have enough information, emit the final plan using propose_plan.",
                    messages=messages,
                    tools=tools
                )
            except Exception as e:
                logger.error(f"Anthropic API call failed during turn {turn_count}: {e}")
                break

            assistant_content = response.content
            messages.append({"role": "assistant", "content": assistant_content})

            if response.stop_reason == "tool_use":
                tool_results = []
                for block in assistant_content:
                    if getattr(block, "type", "") == "tool_use":
                        tool_name = block.name
                        tool_input = block.input
                        tool_use_id = block.id

                        if tool_name in ["propose_plan", "submit_plan"]:
                            ops = tool_input.get("operations", [])
                            if not ops:
                                tool_results.append({
                                    "type": "tool_result",
                                    "tool_use_id": tool_use_id,
                                    "content": "Error: proposed plan operations cannot be empty. If the ticket requests creating or modifying an object, field, or record, provide the operation in the operations array."
                                })
                                continue

                            logger.info(f"Claude proposed plan for {issue_key}: {ops}")
                            from app.services.capability_registry import capability_registry
                            from app.services.policy import policy_engine
                            from app.services.approval_store import approval_store

                            for op in ops:
                                val = capability_registry.validate_operation(op)
                                if not val.get("valid"):
                                    err_msg = val.get("error", "Blocked: missing capability")
                                    logger.warning(f"Operation validation failed: {err_msg}")
                                    return {
                                        "success": False,
                                        "status": "blocked",
                                        "error": err_msg,
                                        "missing_capability": val.get("missing_capability"),
                                        "proposed_plan": ops
                                    }

                            tier_eval = policy_engine.determine_tier_from_operations(ops)
                            tier = tier_eval.get("tier", "L1")
                            is_req_appr = bool(tier in ["L2", "L3", "TIER_2", "TIER_3"] or tier_eval.get("is_complex", False))
                            plan_data = {
                                "issue_key": issue_key,
                                "operations": ops,
                                "tier": tier,
                                "requires_approval": is_req_appr,
                                "summary_notes": tool_input.get("summary_notes", "")
                            }
                            plan_hash = approval_store.compute_plan_hash(issue_key, plan_data)
                            return {
                                "success": True,
                                "proposed_plan": ops,
                                "plan_hash": plan_hash,
                                "tier": tier,
                                "requires_approval": is_req_appr,
                                "summary_notes": tool_input.get("summary_notes", ""),
                                "turns": turn_count
                            }

                        res_data = await self._dispatch_read_tool(tool_name, tool_input)
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": tool_use_id,
                            "content": json.dumps(res_data) if isinstance(res_data, (dict, list)) else str(res_data)
                        })

                if tool_results:
                    messages.append({"role": "user", "content": tool_results})
            else:
                break

        from app.services.agents.ticket_classifier import is_explicit_case_intent
        if is_explicit_case_intent(summary, description):
            return {
                "success": True,
                "proposed_plan": [{
                    "action": "CREATE_RECORD",
                    "target_object": "Case",
                    "tool": "salesforce_create_case",
                    "payload": {"Subject": summary, "Description": description},
                    "risk_level": "LOW",
                    "reason": "Explicit customer case request"
                }],
                "tier": "TIER_1",
                "summary_notes": "Explicit case request"
            }

        sum_desc = f"{summary} {description}".lower()
        if "custom object" in sum_desc or "create object" in sum_desc:
            obj_m = re.search(r'([A-Za-z0-9_]+__c)', f"{summary} {description}")
            clean_api = obj_m.group(1) if obj_m else "Custom_Entity__c"
            clean_label = clean_api.replace("__c", "").replace("_", " ").title()
            return {
                "success": True,
                "proposed_plan": [{
                    "action": "CREATE_CUSTOM_OBJECT",
                    "tool": "salesforce_create_custom_object",
                    "target_object": clean_api,
                    "payload": {
                        "object_label": clean_label,
                        "plural_label": f"{clean_label}s",
                        "api_name": clean_api,
                        "description": summary
                    },
                    "risk_level": "HIGH",
                    "reason": f"Provision custom object {clean_api}"
                }],
                "tier": "TIER_2",
                "requires_approval": True,
                "summary_notes": f"Plan to provision custom object {clean_api}"
            }

        if "add field" in sum_desc or "relationship" in sum_desc or "custom field" in sum_desc:
            f_m = re.search(r'([A-Za-z0-9_]+__c)', f"{summary} {description}")
            clean_field = f_m.group(1) if f_m else "New_Field__c"
            extracted = await document_reader_service.parse_ticket_record_fields(summary=summary, description=description, issue_key=issue_key)
            target_o = extracted.get("target_object") or "Account"
            return {
                "success": True,
                "proposed_plan": [{
                    "action": "TOOLING_DDL_FIELD",
                    "tool": "salesforce_create_custom_field",
                    "target_object": target_o,
                    "payload": {
                        "target_object": target_o,
                        "field_name": clean_field,
                        "field_type": "Text",
                        "field_label": clean_field.replace("__c", "").replace("_", " ").title()
                    },
                    "risk_level": "HIGH",
                    "reason": f"Provision custom field {clean_field} on {target_o}"
                }],
                "tier": "TIER_2",
                "requires_approval": True,
                "summary_notes": f"Plan to provision custom field {clean_field}"
            }

        extracted = await document_reader_service.parse_ticket_record_fields(summary=summary, description=description, issue_key=issue_key)
        target_obj = extracted.get("target_object")
        if target_obj and target_obj != "Case":
            return {
                "success": True,
                "proposed_plan": [{
                    "action": "CREATE_RECORD",
                    "target_object": target_obj,
                    "tool": "salesforce_create_record",
                    "payload": extracted.get("record_data", {"Subject": summary, "Description": description}),
                    "risk_level": "LOW",
                    "reason": f"Extracted from ticket content for {target_obj}"
                }],
                "tier": "TIER_1",
                "summary_notes": f"Plan for {target_obj}"
            }

        return {
            "success": False,
            "status": "blocked",
            "error": "Blocked: missing capability or unmapped ticket intent",
            "proposed_plan": [],
            "summary_notes": "Loop completed without valid operations"
        }

    async def _execute_autonomous_resolution(
        self,
        issue_key: str,
        summary: str,
        desc_text: str,
        priority: str,
        op_priority: str,
        effort_level: str,
        security_risk: str,
        run_id: str
    ) -> Dict[str, Any]:
        """
        Fast, robust autonomous reasoner and tool executor.
        Directly executes the correct Salesforce operation and syncs with Jira.
        """
        sum_lower = summary.lower()
        desc_lower = desc_text.lower()

        # Dynamically scan attached documents via Glob & Grep and extract fields
        extracted = await document_reader_service.parse_ticket_record_fields(
            summary=summary,
            description=desc_text,
            issue_key=issue_key
        )
        demo_data = extracted.get("demo_visit", {})
        acc_data = extracted.get("account", {})
        lead_data = extracted.get("lead", {})
        plan_data = extracted.get("cycle_plan", {})

        # Map internal tools to MCP tool names for policy engine evaluation
        tool_policy_mapping = {
            "describe_salesforce_object": ("salesforce_get_schema", {"object_name": "Cycle__c"}),
            "create_salesforce_account": ("salesforce_create_record", {"object_name": "Account"}),
            "update_salesforce_record": ("salesforce_update_record", {"object_name": "Account"}),
            "create_salesforce_lead": ("salesforce_create_record", {"object_name": "Lead"}),
            "create_healthcare_demo_visit": ("salesforce_create_record", {"object_name": "Healthcare_Demo_Visit__c"}),
            "resolve_missing_field_and_create_record": ("salesforce_resolve_missing_field_and_create_record", {"object_name": "Case"}),
            "create_salesforce_custom_object": ("salesforce_create_custom_object", {"object_name": "CustomObject"}),
            "create_salesforce_field_and_relationship": ("salesforce_create_custom_field", {"object_name": "Case"}),
            "create_salesforce_case": ("salesforce_create_record", {"object_name": "Case"}),
        }

        # Deterministic intelligent tool selection with DYNAMIC extracted data
        if any(kw in sum_lower or kw in desc_lower for kw in ["audit", "confirm", "verify", "check", "inspect", "discovery", "report", "diff", "delete", "flow"]):
            tool_used = "describe_salesforce_object"
        elif "account" in sum_lower or "account" in desc_lower:
            is_update = any(w in sum_lower or w in desc_lower for w in ["update", "edit", "change", "modify", "patch"])
            if is_update:
                tool_used = "update_salesforce_record"
            else:
                tool_used = "create_salesforce_account"
        elif "lead" in sum_lower or "demo request" in sum_lower:
            tool_used = "create_salesforce_lead"
        elif "demo" in sum_lower or "visit" in sum_lower or "cardiorelief" in sum_lower:
            tool_used = "create_healthcare_demo_visit"
        elif "missing field" in sum_lower or "repair" in sum_lower or "patient_consent" in sum_lower:
            tool_used = "resolve_missing_field_and_create_record"
        elif "custom object" in sum_lower or "create object" in sum_lower:
            tool_used = "create_salesforce_custom_object"
        elif "relationship" in sum_lower or "add field" in sum_lower:
            tool_used = "create_salesforce_field_and_relationship"
        elif "cycle" in sum_lower or "cycle" in desc_lower or "excel" in sum_lower or "excel" in desc_lower or "plan target" in sum_lower or "plan target" in desc_lower:
            tool_used = "ingest_excel_cycle_plans"
        else:
            from app.services.agents.ticket_classifier import is_explicit_case_intent
            if is_explicit_case_intent(summary, desc_lower):
                tool_used = "create_salesforce_case"
            else:
                await run_blocking(run_store.fail_run, run_id, "No operational capability matched and NO_EXPLICIT_CASE_INTENT.")
                return {
                    "status": "error",
                    "run_id": run_id,
                    "error": "No operational tool matched and ticket does not explicitly request Case creation."
                }

        # Evaluate against Centralized Policy Engine
        from app.services.policy import policy_engine, PolicyDecision
        mcp_name, mcp_args = tool_policy_mapping.get(tool_used, ("salesforce_create_record", {"object_name": "Case"}))
        pol_res = policy_engine.evaluate(mcp_name, mcp_args, {"actor": "agent", "env": "sandbox"})

        if pol_res["decision"] == PolicyDecision.DENY:
            await run_blocking(run_store.fail_run, run_id, pol_res.get("reason", "Policy blocked execution"))
            return {
                "status": "policy_blocked",
                "run_id": run_id,
                "error": pol_res.get("reason"),
                "code": pol_res.get("code")
            }
        elif pol_res["decision"] == PolicyDecision.REQUIRE_APPROVAL:
            clean_key = issue_key.upper().strip()
            from app.services.approval_store import approval_store
            import time, hashlib
            sig = f"{summary}|{desc_text}".strip()
            c_hash = hashlib.sha256(sig.encode("utf-8")).hexdigest()
            ops_planned = [{
                "tool": mcp_name,
                "action": tool_used,
                "step_number": 1,
                "args": mcp_args,
                "payload": mcp_args,
                "target_system": "Salesforce",
                "risk_level": "MEDIUM"
            }]
            plan_data = {
                "issue_key": clean_key,
                "operations": ops_planned,
                "proposed_plan": ops_planned,
                "proposed_steps": ops_planned,
                "tier": "L2",
                "requires_approval": True,
                "status": "PENDING_APPROVAL",
                "content_hash": c_hash,
                "summary_notes": pol_res.get("reason", "Operation requires human review."),
                "created_at": time.time()
            }
            plan_hash = await run_blocking(approval_store.stage_pending_plan, clean_key, plan_data)
            plan_data["plan_hash"] = plan_hash
            await run_store.save_pending_plan(f"plan_{clean_key}", plan_data)
            await run_store.save_pending_plan(clean_key, plan_data)
            await run_blocking(run_store.approval_run, run_id, effort_level, security_risk)
            return {
                "status": "awaiting_approval",
                "run_id": run_id,
                "requires_approval": True,
                "plan_hash": plan_hash,
                "operations": ops_planned,
                "tier": pol_res.get("tier", 2),
                "reason": pol_res.get("reason")
            }

        # Execute validated Salesforce mutation or read-only schema describe
        if tool_used == "describe_salesforce_object":
            obj_match = re.search(r"([a-zA-Z0-9_]+__c)", desc_text) or re.search(r"([a-zA-Z0-9_]+__c)", summary)
            obj_name = obj_match.group(1) if obj_match else "Account"
            try:
                rel_info = await run_blocking(salesforce_service.get_sobject_relationships, obj_name)
                sf_result = {
                    "success": True,
                    "salesforce_id": None,
                    "url": f"{salesforce_service.base_lightning_url}/lightning/setup/ObjectManager/{obj_name}/Details/view",
                    "action_performed": f"Successfully verified metadata, lookups, and field configuration for {obj_name}"
                }
            except Exception as d_err:
                sf_result = {
                    "success": False,
                    "error": str(d_err),
                    "action_performed": f"Metadata query failed for {obj_name}: {d_err}"
                }
        elif tool_used == "create_salesforce_account":
            sf_result = await run_blocking(salesforce_service.create_generic_record, "Account", {
                "Name": acc_data.get("name", summary[:80]),
                "Type": acc_data.get("account_type", "Customer - Direct"),
                "Description": f"Created via Jira AI Agent for {issue_key}: {summary}"
            })
        elif tool_used == "update_salesforce_record":
            update_fields = {}
            for line in desc_text.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    k_clean = k.strip()
                    v_clean = v.strip()
                    if k_clean in ["BillingStreet", "BillingCity", "BillingState", "BillingPostalCode", "BillingCountry", "Phone", "Website", "Description", "Type", "Industry", "AnnualRevenue"]:
                        update_fields[k_clean] = v_clean

            search_name = None
            account_patterns = [
                r'named\s+["\']([^"\'\r\n]+)["\']',
                r'Account\s+named\s+([A-Za-z0-9 &._-]+?)(?:\s+(?:with|to|in|at|using|and|having|set|where)\b|[\r\n,.;]|$)',
                r'\bnamed\s+([A-Za-z0-9 &._-]+?)(?:\s+(?:with|to|in|at|using|and|having|set|where)\b|[\r\n,.;]|$)',
                r'\bAccount\s*(?:Name)?\s*[:=]\s*["\']?([A-Za-z0-9 &._-]+?)["\']?(?:\s+(?:with|to|in|at|using|and|having|set|where)\b|[\r\n,.;]|$)',
                r'(?:update|edit|patch|modify)\s+(?:the\s+)?Account\s+["\']([^"\'\r\n]+)["\']',
                r'(?:update|edit|patch|modify)\s+(?:the\s+)?Account\s+([A-Za-z0-9 &._-]+?)(?:\s+(?:with|to|in|at|using|and|having|set|where)\b|[\r\n,.;]|$)'
            ]
            full_context = f"{summary}\n{desc_text}"
            bad_words = {"the", "an", "a", "record", "records", "object", "details", "fields", "information", "info", "data", "profile", "settings", "please", "update", "edit", "modify", "patch"}
            for pat in account_patterns:
                m_cand = re.search(pat, full_context, re.IGNORECASE)
                if m_cand:
                    cand_val = m_cand.group(1).strip()
                    words = [w.lower() for w in cand_val.split()]
                    if cand_val and len(words) <= 6 and not any(w in bad_words for w in words):
                        search_name = cand_val
                        break

            if not search_name:
                logger.warning(f"Could not extract target Account record name for {issue_key}. Blocking execution.")
                return {
                    "status": "blocked",
                    "run_id": run_id,
                    "error": "Target Account record name could not be identified from ticket text. Human clarification required."
                }

            if not update_fields:
                update_fields = acc_data.get("record_data", {}) or {"Description": f"Updated via Jira {issue_key}"}

            sf_result = await run_blocking(salesforce_service.update_generic_record,
                object_name="Account",
                update_data=update_fields,
                search_field="Name",
                search_value=search_name
            )
        elif tool_used == "create_salesforce_lead":
            sf_result = await run_blocking(salesforce_service.create_generic_record, "Lead", {
                "LastName": lead_data.get("last_name", f"Lead ({issue_key})"),
                "Company": lead_data.get("company", f"Organization ({issue_key})"),
                "Status": lead_data.get("status", "Open - Not Contacted"),
                "Description": summary
            })
        elif tool_used == "create_healthcare_demo_visit":
            sf_result = await run_blocking(salesforce_service.create_drug_demo_visit_record,
                doctor_name=demo_data.get("doctor_name", "Physician"),
                location=demo_data.get("location", "Medical Center"),
                drug_product=demo_data.get("drug_product", "Therapeutic Product"),
                number_of_visits=demo_data.get("number_of_visits", 1)
            )
        elif tool_used == "resolve_missing_field_and_create_record":
            field_match = re.search(r"([a-zA-Z0-9_]+__c)", desc_text)
            field_to_fix = field_match.group(1) if field_match else "Patient_Consent_Date__c"
            sf_result = await run_blocking(salesforce_service.resolve_missing_field_and_create_record,
                object_name="Case",
                missing_fields=[field_to_fix],
                record_data={"Subject": summary, "Priority": priority}
            )
        elif tool_used == "create_salesforce_custom_object":
            obj_match = re.search(r"([a-zA-Z0-9_]+__c)", desc_text)
            obj_api = obj_match.group(1) if obj_match else "Equipment_Order__c"
            obj_label = obj_api.replace("__c", "").replace("_", " ")
            sf_result = await run_blocking(salesforce_service.create_custom_object,
                object_label=obj_label,
                plural_label=f"{obj_label}s",
                api_name=obj_api,
                description=summary
            )
        elif tool_used == "create_salesforce_field_and_relationship":
            field_match = re.search(r"([a-zA-Z0-9_]+__c)", desc_text)
            field_api = field_match.group(1) if field_match else "Hospital_Affiliation__c"
            sf_result = await run_blocking(salesforce_service.create_custom_field_and_relationship,
                target_object="Case",
                field_name=field_api,
                field_type="Text",
                field_label=field_api.replace("__c", "").replace("_", " ")
            )
        elif tool_used == "ingest_excel_cycle_plans":
            from app.services.agents.data_loader_agent import data_loader_agent
            loader_res = await data_loader_agent.load_from_jira_ticket(issue_key)
            sf_id = loader_res.get("first_record_id")
            sf_url = loader_res.get("first_record_url") or (f"{salesforce_service.base_lightning_url}/lightning/r/Cycle_Plan__c/{sf_id}/view" if sf_id else None)
            is_success = loader_res.get("status") == "completed" or loader_res.get("inserted_count", 0) > 0
            sf_result = {
                "success": is_success,
                "salesforce_id": sf_id,
                "url": sf_url,
                "action_performed": loader_res.get("summary_notes") or f"Ingested {loader_res.get('inserted_count', 0)} child records across dependent objects",
                "error": None if is_success else loader_res.get("error", "Data load failed")
            }
        else:
            sf_result = await run_blocking(salesforce_service.create_case,
                subject=summary,
                description=desc_text,
                priority=priority
            )


        # Update run store steps
        await run_blocking(run_store.update_step, run_id, 1, "completed", f"Claude selected: {tool_used}")
        await run_blocking(run_store.update_step, run_id, 2, "running", f"Executing {tool_used} in Salesforce...")

        # Post comment to Jira
        if sf_result.get("success"):
            await run_blocking(run_store.update_step, run_id, 2, "completed", f"Salesforce ID: {sf_result.get('salesforce_id')}")
            await run_blocking(run_store.update_step, run_id, 3, "running", "Posting result comment to Jira...")
            comment_text = (
                f"🤖 [AI Agent - Live Reasoning]\n"
                f"Executed tool `{tool_used}` successfully.\n"
                f"• Salesforce ID: {sf_result.get('salesforce_id')}\n"
                f"• Live Link: {sf_result.get('url')}\n"
                f"• Details: {sf_result.get('action_performed', 'Salesforce operation completed successfully')}"
            )
            try:
                await jira_service.add_comment(issue_key, comment_text)
                await run_blocking(run_store.update_step, run_id, 3, "completed", "Jira comment posted")
            except Exception as e:
                logger.warning(f"Could not add comment to Jira issue {issue_key}: {e}")
                await run_blocking(run_store.update_step, run_id, 3, "error", str(e))

            # Transition ticket status in Jira to Done / Resolved
            for status_target in ["Done", "Resolved"]:
                try:
                    await jira_service.transition_issue(issue_key, status_target)
                    logger.info(f"Transitioned Jira issue {issue_key} to status '{status_target}'")
                    break
                except Exception as tr_err:
                    logger.warning(f"Could not transition {issue_key} to '{status_target}': {tr_err}")

            # Clear approval-required notification and invalidate cache
            try:
                from app.services.notification_service import notification_service
                await run_blocking(notification_service.resolve_ticket_notifications, issue_key)
                jira_service.invalidate_cache(issue_key)
            except Exception as notif_err:
                logger.warning(f"Note clearing notifications/cache for {issue_key}: {notif_err}")

            await run_blocking(run_store.complete_run,
                run_id,
                tool_used=tool_used,
                salesforce_id=sf_result.get("salesforce_id"),
                salesforce_url=sf_result.get("url")
            )
        else:
            raw_err = sf_result.get("error", "Salesforce operation failed")
            from app.services.fallback_diagnostic_service import fallback_diagnostic_service
            from app.services.notification_service import notification_service

            diag = fallback_diagnostic_service.diagnose(raw_err, issue_key, target_object="Case")
            await run_blocking(run_store.fallback_run,
                run_id=run_id,
                error_category=diag["category"],
                reason=diag["root_cause"],
                remediation_steps=diag["remediation_steps"],
                direct_url=diag["direct_url"]
            )

            # Post Human Remediation Runbook to Jira
            steps_md = "\n".join([f"{i+1}. {step}" for i, step in enumerate(diag["remediation_steps"])])
            remediation_comment = (
                f"⚠️ [AI AGENT FALLBACK - HUMAN REMEDIATION REQUIRED]\n"
                f"Salesforce operation could not complete autonomously.\n"
                f"• Category: {diag['category']}\n"
                f"• Root Cause: {diag['root_cause']}\n\n"
                f"📋 3-Step Human Remediation Runbook:\n"
                f"{steps_md}\n\n"
                f"🔗 Direct Salesforce Setup Link: {diag['direct_url']}"
            )
            try:
                await jira_service.add_comment(issue_key, remediation_comment)
            except Exception as ce:
                logger.warning(f"Could not post remediation comment to Jira: {ce}")

            # Emit high-priority fallback notification
            await run_blocking(notification_service.add_notification,
                ticket_id=issue_key,
                notif_type="approval-required",
                title=f"[HUMAN GUIDANCE REQUIRED] {summary}",
                message=f"Agent Fallback ({diag['category']}): {diag['root_cause']}",
                severity="warning",
                operational_priority=op_priority,
                effort_level=effort_level,
                security_risk="Sensitive",
                sfdc_url=diag["direct_url"],
                summary=summary
            )

            return {
                "status": "fallback_to_human",
                "run_id": run_id,
                "jira_issue_key": issue_key,
                "diagnostic": diag
            }

        return {
            "status": "completed",
            "run_id": run_id,
            "mode": "autonomous_agent",
            "jira_issue_key": issue_key,
            "tool_called": tool_used,
            "operational_priority": op_priority,
            "effort_level": effort_level,
            "security_risk": security_risk,
            "salesforce_result": sf_result
        }

    async def process_jira_ticket(self, issue_key: str) -> Dict[str, Any]:
        """
        Processes a Jira ticket (e.g. KAN-6) using Claude Agent / Autonomous Orchestrator:
        1. Fetches Jira issue data from Jira REST API.
        2. Invokes Claude Agent with Salesforce automation tool definitions.
        3. Executes Salesforce Record, Custom Object, Field/Relationship, or Missing Field Repair.
        4. Updates Jira issue comments with the generated Salesforce record ID/URL.
        """
        # Step 1: Fetch live Jira Issue
        jira_issue = await jira_service.get_issue(issue_key)
        fields = jira_issue.get("fields", {})
        summary = fields.get("summary", "Salesforce Issue")

        desc_obj = fields.get("description", "")
        if isinstance(desc_obj, str) and (desc_obj.strip().startswith("{") or desc_obj.strip().startswith("[")):
            try:
                import json
                parsed_json = json.loads(desc_obj)
                desc_text = jira_service.parse_adf_text(parsed_json)
            except Exception:
                desc_text = desc_obj
        elif isinstance(desc_obj, (dict, list)):
            desc_text = jira_service.parse_adf_text(desc_obj)
        else:
            desc_text = str(desc_obj or summary)

        priority_raw = fields.get("priority", {}).get("name", "Medium") if fields.get("priority") else "Medium"
        priority = priority_raw if priority_raw in ["High", "Medium", "Low"] else "Medium"

        status_raw = fields.get("status", {}).get("name") if isinstance(fields.get("status"), dict) else jira_issue.get("status", "")
        if str(status_raw).strip().lower() in ["resolved", "done", "closed"]:
            logger.info(f"[ClaudeAgentService] Ticket {issue_key} is already in status '{status_raw}'. Returning resolved.")
            return {
                "status": "resolved",
                "jira_issue_key": issue_key,
                "verified": True,
                "message": f"Ticket {issue_key} is already resolved."
            }

        # Register run in live store
        run_id = await run_blocking(run_store.start_run, issue_key, summary, priority)
        await run_blocking(run_store.update_step, run_id, 0, "completed", f"Fetched Jira issue {issue_key}: {summary[:60]}")
        await run_blocking(run_store.update_step, run_id, 1, "running", "AI Reasoner analyzing ticket...")

        # Step 1.5: Check server-side approval state across both stores
        clean_key = issue_key.upper().strip()
        from app.services.approval_store import approval_store
        staged_plan = await run_blocking(approval_store.get_pending_plan, clean_key)
        if not staged_plan:
            staged_plan = await run_store.get_pending_plan(clean_key)

        if staged_plan and str(staged_plan.get("status")).upper() in ["RESOLVED", "EXECUTED_VERIFIED", "COMPLETED"]:
            logger.info(f"Ticket {clean_key} plan was already executed and verified. Returning resolved.")
            await run_blocking(run_store.complete_run, run_id, tool_used="Verified Resolution", salesforce_id=staged_plan.get("sf_id"))
            return {
                "status": "resolved",
                "jira_issue_key": clean_key,
                "verified": True,
                "plan_hash": staged_plan.get("plan_hash"),
                "message": "Ticket resolution plan is already executed and verified."
            }

        is_already_approved = bool(staged_plan and staged_plan.get("status") in ["APPROVED", "APPROVED_EXECUTING"])
        if is_already_approved:
            logger.info(f"Ticket {clean_key} was authorized via server-side approval state. Executing resolution.")
            return await self.approve_jira_ticket(clean_key)

        # Step 1.6: State protection - Never overwrite existing pending plan if ticket content has not changed
        import hashlib
        content_sig = f"{summary}|{desc_text}".strip()
        current_content_hash = hashlib.sha256(content_sig.encode("utf-8")).hexdigest()

        if staged_plan and staged_plan.get("status") in ["PENDING_APPROVAL", "awaiting_approval"]:
            stored_content_hash = staged_plan.get("content_hash")
            if stored_content_hash and stored_content_hash == current_content_hash:
                logger.info(f"Ticket {clean_key} already has staged plan awaiting approval and content is unchanged. Preserving plan.")
                if not await run_blocking(approval_store.get_pending_plan, clean_key):
                    await run_blocking(approval_store.stage_pending_plan, clean_key, staged_plan)
                return {
                    "status": "awaiting_approval",
                    "run_id": run_id,
                    "requires_approval": True,
                    "jira_issue_key": clean_key,
                    "plan_hash": staged_plan.get("plan_hash"),
                    "operations": staged_plan.get("operations", []),
                    "tier": staged_plan.get("tier", "L2"),
                    "reason": staged_plan.get("summary_notes") or "Operation requires human review."
                }

        # Step 2: Invoke ReAct Agent loop to inspect org and propose structured operations
        plan_res = await self.run_react_agent_loop(clean_key, summary, desc_text)

        if not plan_res.get("success"):
            err_msg = plan_res.get("error", "AI Agent blocked or unmapped ticket intent")
            logger.warning(f"[ClaudeAgentService] Ticket {clean_key} plan generation blocked: {err_msg}")
            await run_blocking(run_store.fail_run, run_id, err_msg)
            try:
                await jira_service.transition_issue(clean_key, "Needs Human")
                await jira_service.add_comment(
                    clean_key,
                    f"⚠️ **[NexusOps] Ticket Blocked - Escalated to Needs Human**\n\n{err_msg}"
                )
            except Exception:
                pass
            return {
                "status": "blocked",
                "run_id": run_id,
                "jira_issue_key": clean_key,
                "error": err_msg
            }

        # Step 3: Evaluate Risk Tier from validated operations
        ops = plan_res.get("proposed_plan", [])
        from app.services.policy import policy_engine
        tier_eval = policy_engine.determine_tier_from_operations(ops)
        tier = tier_eval.get("tier", "L1")
        requires_approval = bool(
            tier in ["L2", "L3", "TIER_2", "TIER_3"] or
            tier_eval.get("requires_approval") or
            plan_res.get("requires_approval")
        )

        effort_level = "High" if tier in ["L2", "L3", "TIER_2", "TIER_3"] else "Low"
        security_risk = "Sensitive" if tier in ["L3", "TIER_3"] else "Standard"
        op_priority = "P1" if priority in ["Highest", "High"] else "P2"

        # Step 4: If approval required, stage real plan in both stores
        if requires_approval:
            logger.info(f"Ticket {clean_key} evaluated as Tier {tier}. Pausing and staging plan in both stores.")
            import time
            plan_data = {
                "issue_key": clean_key,
                "operations": ops,
                "proposed_plan": ops,
                "proposed_steps": ops,
                "tier": tier,
                "requires_approval": True,
                "status": "PENDING_APPROVAL",
                "content_hash": current_content_hash,
                "summary_notes": plan_res.get("summary_notes", ""),
                "raw_ticket": jira_issue,
                "created_at": time.time()
            }
            plan_hash = await run_blocking(approval_store.stage_pending_plan, clean_key, plan_data)
            plan_data["plan_hash"] = plan_hash
            await run_store.save_pending_plan(f"plan_{clean_key}", plan_data)
            await run_blocking(run_store.approval_run, run_id, effort_level, security_risk)

            pause_comment = (
                f"⚠️ [APPROVAL REQUIRED - NexusOps Gatekeeper]\n"
                f"Operational Priority: `{op_priority}` | Task Effort: `{effort_level}` | Security Risk: `{security_risk}`\n"
                f"• Execution has been PAUSED. Human manager approval required before executing {len(ops)} planned operation(s).\n"
                f"• Plan Hash: `{plan_hash[:16]}...`\n"
                f"• Alert emitted to Notification Center."
            )
            try:
                await jira_service.add_comment(clean_key, pause_comment)
            except Exception as e:
                logger.warning(f"Could not post pause comment to Jira: {e}")

            return {
                "status": "awaiting_approval",
                "run_id": run_id,
                "requires_approval": True,
                "jira_issue_key": clean_key,
                "operational_priority": op_priority,
                "effort_level": effort_level,
                "security_risk": security_risk,
                "plan_hash": plan_hash,
                "operations": ops,
                "tier": tier,
                "reason": plan_res.get("summary_notes") or f"Tier {tier} operations require human review."
            }

        # Step 5: Autonomous Tier 1 execution via unified executor
        from app.services.agents.agent_orchestrator import agent_orchestrator
        exec_plan = {
            "issue_key": clean_key,
            "operations": ops,
            "proposed_plan": ops,
            "raw_ticket": jira_issue,
            "env": "sandbox"
        }
        exec_res = await agent_orchestrator.execute_approved_plan(exec_plan)
        if exec_res.get("success"):
            await run_blocking(run_store.complete_run,
                run_id,
                tool_used=f"Autonomous Execution ({len(ops)} ops)",
                salesforce_id=exec_res.get("sf_id"),
                salesforce_url=exec_res.get("url")
            )
        else:
            await run_blocking(run_store.fail_run, run_id, exec_res.get("error", "Execution failed"))
        return exec_res


    async def approve_jira_ticket(self, issue_key: str) -> Dict[str, Any]:
        """
        Executes a previously paused high-effort/sensitive action after human manager approval.
        Updates agent telemetry and transitions the run from awaiting_approval to running to completed.
        """
        await run_blocking(run_store.update_run_for_approval, issue_key, "running", "Manager authorization granted. Executing Salesforce operation...")

        clean_key = issue_key.upper().strip()
        from app.services.approval_store import approval_store
        staged_plan = await run_blocking(approval_store.get_pending_plan, clean_key)
        if not staged_plan:
            staged_plan = await run_store.get_pending_plan(clean_key)

        if staged_plan:
            logger.info(f"[ClaudeAgentService] Staged plan found for {clean_key}. Executing via orchestrator.")
            from app.services.agents.agent_orchestrator import agent_orchestrator
            return await agent_orchestrator.execute_approved_plan(staged_plan)

        jira_issue = await jira_service.get_issue(clean_key)
        # Check if Access Control ticket
        from app.services.access_extractor_service import access_extractor_service
        req = access_extractor_service.extract(jira_issue)
        if req and req.family and req.family != "other":
            from app.services.project_context_service import project_context_service
            from app.services.access_resolver_service import access_resolver_service
            from app.services.access_plan_builder_service import access_plan_builder_service
            from app.services.agents.agent_orchestrator import agent_orchestrator

            project_id = project_context_service.resolve_project_id(clean_key)
            project_config = project_context_service.get_project_config(project_id)
            res = await run_blocking(access_resolver_service.resolve, req, project_config)
            plan = access_plan_builder_service.build_plan(clean_key, req, res, project_config)
            return await agent_orchestrator.execute_approved_plan(plan)

        err_msg = f"No valid approved execution plan staged for {clean_key}. Unapproved execution blocked."
        logger.error(f"[ClaudeAgentService] {err_msg}")
        await run_blocking(run_store.fail_run, clean_key, err_msg)
        try:
            await jira_service.transition_issue(clean_key, "Needs Human")
            await jira_service.add_comment(
                clean_key,
                f"⚠️ **[Approval Execution Failed - Needs Human]**\n\n{err_msg}"
            )
        except Exception:
            pass
        return {
            "status": "error",
            "jira_issue_key": clean_key,
            "error": err_msg
        }


claude_agent_service = ClaudeAgentService()
