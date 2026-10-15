"""
Capability Registry
Builds a unified capability catalog from the MCP tool manifests (salesforce_mcp_registry and ops_mcp_registry)
at startup. Exposes tools, schemas, read/write classification, risk tiers, and validation methods.
"""

import logging
from typing import Dict, Any, List, Optional
from app.services.salesforce_mcp_service import salesforce_mcp_registry
from app.services.ops_mcp_service import ops_mcp_registry
from app.services.jira_mcp_service import jira_mcp_registry
from app.services.policy import WRITE_TOOLS

logger = logging.getLogger("capability_registry")
logger.setLevel(logging.INFO)

class CapabilityDescriptor:
    def __init__(self, name: str, description: str, parameters: Dict[str, Any], is_write: bool, risk_tier: int, source_registry: str):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.is_write = is_write
        self.risk_tier = risk_tier  # 1: Low/Read-only, 2: State/Schema mutation, 3: Destructive
        self.source_registry = source_registry

    @property
    def is_read_only(self) -> bool:
        return not self.is_write

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
            "is_write": self.is_write,
            "risk_tier": self.risk_tier,
            "source_registry": self.source_registry
        }

class CapabilityRegistry:
    def __init__(self):
        self._capabilities: Dict[str, CapabilityDescriptor] = {}
        self._initialized: bool = False
        self.initialize()

    def initialize(self):
        """Builds capability list from MCP tool manifests at startup."""
        self._capabilities.clear()

        # 1. Salesforce MCP Tools
        sf_tools = salesforce_mcp_registry.get_tool_definitions()
        for t in sf_tools:
            name = t["name"]
            is_write = name in WRITE_TOOLS
            tier = 3 if any(d in name for d in ["delete", "drop", "truncate"]) else (2 if is_write else 1)
            self._capabilities[name] = CapabilityDescriptor(
                name=name,
                description=t.get("description", ""),
                parameters=t.get("parameters", {}),
                is_write=is_write,
                risk_tier=tier,
                source_registry="salesforce_mcp"
            )

        # 2. Ops MCP Tools
        ops_tools = ops_mcp_registry.get_tool_definitions()
        for t in ops_tools:
            name = t["name"]
            is_write = name in WRITE_TOOLS
            tier = 3 if any(d in name for d in ["deactivate", "delete", "remove"]) else (2 if is_write else 1)
            self._capabilities[name] = CapabilityDescriptor(
                name=name,
                description=t.get("description", ""),
                parameters=t.get("parameters", {}),
                is_write=is_write,
                risk_tier=tier,
                source_registry="ops_mcp"
            )

        # 3. Jira MCP Tools
        jira_tools = jira_mcp_registry.get_tool_definitions()
        for t in jira_tools:
            name = t["name"]
            is_write = name in WRITE_TOOLS
            tier = 3 if any(d in name for d in ["delete", "drop", "truncate"]) else (2 if is_write else 1)
            self._capabilities[name] = CapabilityDescriptor(
                name=name,
                description=t.get("description", ""),
                parameters=t.get("parameters", {}),
                is_write=is_write,
                risk_tier=tier,
                source_registry="jira_mcp"
            )

        self._initialized = True
        logger.info(f"[CapabilityRegistry] Initialized with {len(self._capabilities)} capabilities.")

    def get_all(self) -> List[Dict[str, Any]]:
        return [c.to_dict() for c in self._capabilities.values()]

    def get_read_only_tools(self) -> List[Dict[str, Any]]:
        return [c.to_dict() for c in self._capabilities.values() if not c.is_write]

    def has_capability(self, name: str) -> bool:
        return name in self._capabilities

    def get_capability(self, name: str) -> Optional[CapabilityDescriptor]:
        return self._capabilities.get(name)

    def validate_operation(self, op: Dict[str, Any]) -> Dict[str, Any]:
        """
        Validates an operation against the capability registry:
        1. Tool exists in registry (handles action aliases)
        2. Args match required schema (normalizes common aliases)
        Returns {'valid': True} or {'valid': False, 'error': '...', 'missing_capability': '...'}
        """
        tool_name = op.get("tool") or op.get("action")
        if not tool_name:
            return {"valid": False, "error": "Operation missing 'tool' attribute"}

        clean_tool = tool_name.lower().strip()
        ACTION_MAP = {
            "create_custom_object": "salesforce_create_custom_object",
            "create_custom_field": "salesforce_create_custom_field",
            "tooling_ddl_field": "salesforce_create_custom_field",
            "create_record": "salesforce_create_record",
            "update_record": "salesforce_update_record",
            "bulk_insert": "ops_hierarchical_bulk_load",
            "bulk_upsert": "salesforce_bulk_upsert_records",
            "assign_perm_set": "ops_assign_permission_set",
            "provision_user": "ops_provision_user",
            "update_issue": "jira_update_issue",
            "transition_issue": "jira_transition_issue",
            "add_comment": "jira_add_comment",
            "add_attachment": "jira_add_attachment",
        }
        mapped_name = ACTION_MAP.get(clean_tool, clean_tool)
        cap = self._capabilities.get(mapped_name)
        if not cap:
            cap = self._capabilities.get(f"salesforce_{clean_tool}") or self._capabilities.get(f"ops_{clean_tool}") or self._capabilities.get(f"jira_{clean_tool}")

        if not cap:
            return {
                "valid": False,
                "error": f"Blocked: missing capability {clean_tool}",
                "missing_capability": clean_tool
            }

        op["tool"] = cap.name
        args = op.get("args") or op.get("parameters") or op.get("payload") or {}

        # Normalize common schema variations
        if cap.name == "salesforce_create_custom_object":
            if "object_label" not in args:
                args["object_label"] = args.get("label") or (op.get("target_object") or "Entity").replace("__c", "").replace("_", " ").title()
            if "plural_label" not in args:
                args["plural_label"] = args.get("pluralLabel") or (f"{args.get('object_label', 'Entity')}s")
            if "api_name" not in args:
                raw_api = args.get("fullName") or args.get("FullName") or op.get("target_object") or f"{args.get('object_label', 'Entity').replace(' ', '_')}__c"
                args["api_name"] = raw_api.split(".")[-1]

        elif cap.name == "salesforce_create_custom_field":
            if "target_object" not in args:
                raw_fn = args.get("FullName") or args.get("fullName") or ""
                if "." in raw_fn:
                    args["target_object"] = raw_fn.split(".")[0]
                else:
                    args["target_object"] = op.get("target_object") or "Account"
            if "field_name" not in args:
                raw_fn = args.get("FullName") or args.get("fullName") or args.get("name")
                if raw_fn:
                    args["field_name"] = raw_fn.split(".")[-1]
                else:
                    args["field_name"] = "New_Field__c"
            meta = args.get("Metadata") if isinstance(args.get("Metadata"), dict) else {}
            if "field_type" not in args:
                args["field_type"] = args.get("type") or meta.get("type") or "Text"
            if "field_label" not in args:
                args["field_label"] = args.get("label") or meta.get("label") or args["field_name"].replace("__c", "").replace("_", " ").title()

        elif cap.name == "salesforce_create_record":
            if "object_name" not in args:
                args["object_name"] = op.get("target_object") or "Account"
            if "record_data" not in args:
                args["record_data"] = {k: v for k, v in args.items() if k != "object_name"}

        elif cap.name == "salesforce_update_record":
            if "object_name" not in args:
                args["object_name"] = op.get("target_object") or "Account"
            if "record_data" not in args:
                args["record_data"] = args.get("update_fields") or {k: v for k, v in args.items() if k not in ["object_name", "search_field", "search_value", "record_id", "project_id", "issue_key"]}

        op["payload"] = args
        req_fields = cap.parameters.get("required", [])
        missing_args = [f for f in req_fields if f not in args]
        if missing_args:
            return {
                "valid": False,
                "error": f"Capability '{cap.name}' missing required arguments: {', '.join(missing_args)}",
                "missing_args": missing_args
            }

        return {"valid": True, "capability": cap.to_dict()}

    async def execute(self, tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """Routes execution to appropriate underlying MCP registry."""
        cap = self._capabilities.get(tool_name.lower().strip())
        if not cap:
            return {"success": False, "error": f"Unknown capability '{tool_name}'"}

        if cap.source_registry == "salesforce_mcp":
            return await salesforce_mcp_registry.execute_tool(cap.name, args)
        elif cap.source_registry == "jira_mcp":
            return await jira_mcp_registry.execute_tool(cap.name, args)
        else:
            return await ops_mcp_registry.execute_tool(cap.name, args)

capability_registry = CapabilityRegistry()
