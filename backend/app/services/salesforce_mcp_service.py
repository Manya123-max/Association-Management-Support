import logging
from typing import Dict, Any, List
from app.core.blocking import run_blocking
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("salesforce_mcp")
logger.setLevel(logging.INFO)

class SalesforceMCPToolRegistry:
    """
    Exposes Salesforce REST & Metadata API operations to Model Context Protocol (MCP) compatible AI Agent clients.
    Implements standard MCP tool descriptors and dynamic execution dispatch for connection verification, read, and write operations.
    """
    
    @staticmethod
    def get_tool_definitions() -> List[Dict[str, Any]]:
        """Return MCP Tool Manifest for Salesforce Agent Tool Calling."""
        return [
            {
                "name": "salesforce_verify_connection",
                "description": "Verifies live OAuth authentication & returns Salesforce Org details (Org ID, Org Name, Org Type, Instance URL).",
                "parameters": {
                    "type": "object",
                    "properties": {}
                }
            },
            {
                "name": "salesforce_get_schema",
                "description": "Retrieves SObject field schema metadata, API names, labels, data types, and required attributes for a target Salesforce object.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "object_name": {
                            "type": "string",
                            "description": "Salesforce object API name (e.g. Account, Contact, Lead, Case, Cycle_Plan__c)"
                        }
                    },
                    "required": ["object_name"]
                }
            },
            {
                "name": "salesforce_query_records",
                "description": "Executes SOQL query to read records from Salesforce with structured JSON output.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "soql": {
                            "type": "string",
                            "description": "SOQL query string (e.g. 'SELECT Id, Name, Status__c FROM Cycle_Plan__c LIMIT 10')"
                        }
                    },
                    "required": ["soql"]
                }
            },
            {
                "name": "soql_query",
                "description": "Executes a parameterized and escaped read-only SOQL query against Salesforce Org.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "SOQL SELECT query string, e.g. SELECT Id, Name, StageName, Amount FROM Opportunity LIMIT 20"
                        }
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "report_aggregate",
                "description": "Runs an aggregate or summary report query over Salesforce data (e.g. active users, opportunities).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "report_type": {
                            "type": "string",
                            "enum": ["active_users", "opportunities", "cases", "custom"],
                            "description": "Type of aggregate report to execute"
                        },
                        "custom_soql": {
                            "type": "string",
                            "description": "Optional custom SOQL aggregation query"
                        }
                    },
                    "required": ["report_type"]
                }
            },
            {
                "name": "salesforce_create_record",
                "description": "Creates a single record in any standard or custom Salesforce SObject with post-write verification gate.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "object_name": {
                            "type": "string",
                            "description": "Target SObject API Name (e.g. Account, Lead, Case, Cycle_Plan__c)"
                        },
                        "record_data": {
                            "type": "object",
                            "description": "Dictionary of record field API names and values"
                        }
                    },
                    "required": ["object_name", "record_data"]
                }
            },
            {
                "name": "salesforce_update_record",
                "description": "Updates an existing record in standard or custom Salesforce SObject with post-write verification gate.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "object_name": {
                            "type": "string",
                            "description": "Target SObject API Name (e.g. Account, Lead, Case)"
                        },
                        "record_data": {
                            "type": "object",
                            "description": "Dictionary of record field API names and updated values"
                        },
                        "search_field": {
                            "type": "string",
                            "description": "Field to search record by (e.g. Name, Id)"
                        },
                        "search_value": {
                            "type": "string",
                            "description": "Value to match for target record"
                        },
                        "record_id": {
                            "type": "string",
                            "description": "Optional exact Salesforce record ID"
                        }
                    },
                    "required": ["object_name"]
                }
            },
            {
                "name": "salesforce_bulk_upsert_records",
                "description": "Bulk inserts or upserts a list of records into a target Salesforce SObject after column mapping.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "object_name": {
                            "type": "string",
                            "description": "Target SObject API Name (e.g. Cycle_Plan__c, Cycle_Plan_Target__c, Lead)"
                        },
                        "records": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "Array of record dicts mapped to valid Salesforce field API names"
                        },
                        "upsert_field": {
                            "type": "string",
                            "description": "Optional External ID field name for upsert operation"
                        }
                    },
                    "required": ["object_name", "records"]
                }
            },
            {
                "name": "salesforce_create_custom_object",
                "description": "Provisions a new Custom Object definition in Salesforce via Metadata API.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "object_label": {"type": "string", "description": "Singular label for the Custom Object"},
                        "plural_label": {"type": "string", "description": "Plural label for the Custom Object"},
                        "api_name": {"type": "string", "description": "Developer API name ending in __c"},
                        "description": {"type": "string", "description": "Purpose and description of the Custom Object"}
                    },
                    "required": ["object_label", "plural_label", "api_name"]
                }
            },
            {
                "name": "salesforce_create_custom_field",
                "description": "Creates a Custom Field or Relationship (Lookup / Master-Detail) on a standard or custom Salesforce SObject.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target_object": {"type": "string", "description": "Object API name e.g. Case, Cycle_Plan__c"},
                        "field_name": {"type": "string", "description": "Developer API Name ending in __c"},
                        "field_type": {"type": "string", "enum": ["Text", "Number", "Date", "Checkbox", "Currency", "Lookup", "MasterDetail"]},
                        "field_label": {"type": "string", "description": "User-facing label for the field"},
                        "related_to_object": {"type": "string", "description": "Target SObject for Lookup / MasterDetail"}
                    },
                    "required": ["target_object", "field_name", "field_type"]
                }
            },
            {
                "name": "salesforce_resolve_missing_field_and_create_record",
                "description": "Detects missing fields on a Salesforce SObject, provisions missing custom fields automatically, and inserts the record.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "object_name": {"type": "string", "description": "Target SObject API name"},
                        "missing_fields": {"type": "array", "items": {"type": "string"}, "description": "List of missing field API names"},
                        "record_data": {"type": "object", "description": "Record field value map to insert into Salesforce"}
                    },
                    "required": ["object_name", "missing_fields", "record_data"]
                }
            }
        ]

    @staticmethod
    async def execute_tool(tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatch Salesforce MCP tool execution requested by AI Agent with mandatory Policy Engine Gateway check."""
        logger.info(f"Executing Salesforce MCP Tool '{tool_name}' with args: {arguments}")
        
        # 1. Mandatory Policy & Approval Engine Gateway Check
        from app.services.policy import policy_engine, PolicyViolationError, PolicyApprovalRequiredError
        try:
            policy_engine.guard(tool_name, arguments)
        except PolicyViolationError as pve:
            logger.warning(f"Salesforce MCP Policy Violation ({tool_name}): {pve}")
            return {
                "success": False,
                "policy_blocked": True,
                "error": str(pve),
                "code": pve.code
            }
        except PolicyApprovalRequiredError as pare:
            logger.info(f"Salesforce MCP Approval Gated ({tool_name}): {pare}")
            return {
                "success": False,
                "requires_approval": True,
                "tier": pare.tier,
                "error": str(pare),
                "code": pare.code
            }

        try:
            if tool_name == "salesforce_verify_connection":
                result = await run_blocking(salesforce_service.test_connection)
                return {"success": result.get("connected", False), "status": result.get("status"), "result": result}

            elif tool_name == "salesforce_get_schema":
                obj_name = arguments.get("object_name", "Account")
                result = await run_blocking(salesforce_service.get_object_schema, obj_name)
                return {"success": True, "result": result}

            elif tool_name in ["salesforce_query_records", "soql_query"]:
                soql = arguments.get("query") or arguments.get("soql", "")
                if not soql:
                    return {"success": False, "error": "Missing SOQL query argument"}
                clean_soql = soql.strip()
                if not clean_soql.upper().startswith("SELECT"):
                    return {"success": False, "error": "Only read-only SELECT queries are permitted in SOQL query tool."}
                try:
                    res = await run_blocking(salesforce_service.query, clean_soql)
                    records = res.get("records", []) if isinstance(res, dict) else (res if isinstance(res, list) else [])
                    return {"success": True, "total_size": len(records), "records": records, "query": clean_soql}
                except Exception as q_err:
                    return {"success": False, "error": str(q_err)}

            elif tool_name == "report_aggregate":
                rtype = arguments.get("report_type", "active_users")
                if rtype == "active_users":
                    q = "SELECT Id, Username, Name, Email, IsActive FROM User WHERE IsActive = true LIMIT 100"
                elif rtype == "opportunities":
                    q = "SELECT Id, Name, StageName, Amount, CloseDate FROM Opportunity LIMIT 100"
                else:
                    q = arguments.get("custom_soql") or "SELECT Id, Name FROM Account LIMIT 50"
                try:
                    res = await run_blocking(salesforce_service.query, q)
                    records = res.get("records", []) if isinstance(res, dict) else (res if isinstance(res, list) else [])
                    return {
                        "success": True,
                        "report_type": rtype,
                        "count": len(records),
                        "summary_data": records
                    }
                except Exception as r_err:
                    return {"success": False, "error": str(r_err)}

            elif tool_name == "salesforce_create_record":
                obj_name = arguments.get("object_name", "Case")
                rec_data = arguments.get("record_data", {})
                
                # Policy Guardrail Check: Block User and PermissionSetAssignment via generic DML tool
                if obj_name.lower() in ["user", "permissionsetassignment"]:
                    return {
                        "success": False,
                        "policy_blocked": True,
                        "error": f"Policy Guardrail Violation: Direct DML on '{obj_name}' is forbidden via generic salesforce_create_record tool. Use ops_provision_user or ops_assign_permission_set tools."
                    }

                result = await run_blocking(salesforce_service.create_generic_record, obj_name, rec_data)
                return {"success": result.get("success", False), "result": result}

            elif tool_name == "salesforce_update_record":
                obj_name = arguments.get("object_name", "Account")
                rec_data = arguments.get("record_data") or arguments.get("update_fields") or {}
                s_field = arguments.get("search_field", "Name")
                s_val = arguments.get("search_value") or arguments.get("Name")
                rec_id = arguments.get("record_id")
                result = await run_blocking(salesforce_service.update_generic_record,
                    object_name=obj_name,
                    update_data=rec_data,
                    search_field=s_field,
                    search_value=s_val,
                    record_id=rec_id
                )
                return {"success": result.get("success", False), "result": result}

            elif tool_name == "salesforce_bulk_upsert_records":
                obj_name = arguments.get("object_name", "Account")
                records = arguments.get("records", [])
                upsert_field = arguments.get("upsert_field")
                result = await run_blocking(salesforce_service.bulk_insert_or_upsert, obj_name, records, upsert_field=upsert_field)
                return {"success": result.get("inserted_count", 0) > 0, "result": result}

            elif tool_name == "salesforce_create_custom_object":
                obj_label = arguments.get("object_label", "Custom Entity")
                plural_label = arguments.get("plural_label", f"{obj_label}s")
                api_name = arguments.get("api_name", "Custom_Entity__c")
                desc = arguments.get("description")
                result = await run_blocking(salesforce_service.create_custom_object, obj_label, plural_label, api_name, desc)
                return {"success": result.get("success", False), "result": result}

            elif tool_name == "salesforce_create_custom_field":
                target_obj = arguments.get("target_object", "Case")
                field_name = arguments.get("field_name", "New_Field")
                field_type = arguments.get("field_type", "Text")
                field_label = arguments.get("field_label")
                related_to = arguments.get("related_to_object")
                result = await run_blocking(salesforce_service.create_custom_field_and_relationship, target_obj, field_name, field_type, field_label, related_to)
                return {"success": result.get("success", False), "result": result}

            elif tool_name == "salesforce_resolve_missing_field_and_create_record":
                obj_name = arguments.get("object_name", "Case")
                missing_fields = arguments.get("missing_fields", [])
                rec_data = arguments.get("record_data", {})
                result = await run_blocking(salesforce_service.resolve_missing_field_and_create_record, obj_name, missing_fields, rec_data)
                return {"success": result.get("success", False), "result": result}

            elif tool_name == "salesforce_query_user":
                usr = arguments.get("username_or_email")
                return await run_blocking(salesforce_service.query_user, usr)

            elif tool_name == "salesforce_provision_user":
                email = arguments.get("email")
                last_name = arguments.get("last_name")
                profile = arguments.get("profile_name", "Standard User")
                req_key = arguments.get("request_key")
                return await run_blocking(salesforce_service.provision_user, email=email, last_name=last_name, profile_name=profile, request_key=req_key)

            elif tool_name == "salesforce_deactivate_user":
                usr = arguments.get("username_or_email")
                req_key = arguments.get("request_key")
                return await run_blocking(salesforce_service.deactivate_user, username_or_email=usr, request_key=req_key)

            elif tool_name == "salesforce_assign_permission_set":
                usr = arguments.get("username_or_email")
                ps_name = arguments.get("permission_set_name")
                req_key = arguments.get("request_key")
                return await run_blocking(salesforce_service.assign_permission_set, username_or_email=usr, permission_set_name=ps_name, request_key=req_key)

            else:
                return {"success": False, "error": f"Unknown Salesforce MCP tool '{tool_name}'"}

        except Exception as e:
            logger.error(f"Salesforce MCP Tool execution error ({tool_name}): {e}")
            return {"success": False, "error": str(e)}

salesforce_mcp_registry = SalesforceMCPToolRegistry()
salesforce_mcp_service = salesforce_mcp_registry
