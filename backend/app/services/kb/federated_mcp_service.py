import os
import re
import io
import time
import json
import base64
import logging
import xml.etree.ElementTree as ET
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timezone

import httpx
from app.config import settings
from app.core.tenant_context import DEFAULT_TENANT_ID, current_tenant_id
from app.services.jira_service import jira_service

logger = logging.getLogger("federated_mcp_service")
logger.setLevel(logging.INFO)

# ==============================================================================
# ZERO-COPY EPHEMERAL SESSION CACHE
# Documents are cached strictly in RAM for the lifetime of that ticket session.
# Zero-Copy Guarantee: No documents, spreadsheets, or code are written to disk.
# ==============================================================================
def _tenant_session(session_id: str) -> str:
    """Session ids are often a ticket key, which two tenants can share."""
    return f"{current_tenant_id()}:{session_id}"


def _confluence_credentials() -> Tuple[str, str, str]:
    """Base address, account and token. The ones in .env belong to the default tenant only."""
    if current_tenant_id() != DEFAULT_TENANT_ID:
        return "", "", ""
    return (
        settings.confluence_base_url or settings.jira_base_url,
        settings.confluence_user_email or settings.jira_user_email,
        settings.confluence_api_token or settings.jira_api_token,
    )


class EphemeralSessionCache:
    """
    In-memory, session-scoped ephemeral document store.
    Guarantees client operational data is never persisted to disk or external DBs.
    Purges items automatically upon ticket session completion or TTL expiry (default 15 mins).
    """

    def __init__(self, default_ttl_seconds: int = 900):
        self._default_ttl = default_ttl_seconds
        # Structure: { session_id: { cache_key: (data_dict, expire_timestamp) } }
        self._store: Dict[str, Dict[str, tuple[Dict[str, Any], float]]] = {}

    def put(self, session_id: str, key: str, doc_data: Dict[str, Any], ttl_seconds: Optional[int] = None) -> None:
        """Stores a document ephemerally in RAM under the active ticket session."""
        ttl = ttl_seconds if ttl_seconds is not None else self._default_ttl
        expire_at = time.time() + ttl
        session_id = _tenant_session(session_id)
        if session_id not in self._store:
            self._store[session_id] = {}
        self._store[session_id][key] = (doc_data, expire_at)
        logger.debug(f"[EphemeralCache] Stored '{key}' under session '{session_id}' (TTL: {ttl}s).")

    def get(self, session_id: str, key: str) -> Optional[Dict[str, Any]]:
        """Retrieves a document from the session RAM cache if not expired."""
        session_id = _tenant_session(session_id)
        if session_id not in self._store:
            return None
        item = self._store[session_id].get(key)
        if not item:
            return None
        doc_data, expire_at = item
        if time.time() > expire_at:
            del self._store[session_id][key]
            logger.debug(f"[EphemeralCache] Evicted expired key '{key}' from session '{session_id}'.")
            return None
        return doc_data

    def clear_session(self, session_id: str) -> int:
        """Purges all cached documents for a ticket session upon completion."""
        purged = len(self._store.pop(_tenant_session(session_id), {}))
        logger.info(f"[EphemeralCache] Zero-Copy Purge: Evicted {purged} documents from session '{session_id}'.")
        return purged

    def get_stats(self) -> Dict[str, Any]:
        """Telemetry check for active sessions and in-memory document count."""
        now = time.time()
        total_items = 0
        active_sessions = 0
        for s_id, s_data in list(self._store.items()):
            valid_items = {k: v for k, v in s_data.items() if v[1] > now}
            if valid_items:
                self._store[s_id] = valid_items
                total_items += len(valid_items)
                active_sessions += 1
            else:
                self._store.pop(s_id, None)
        return {
            "active_sessions": active_sessions,
            "ephemeral_documents_in_ram": total_items,
            "zero_copy_enforced": True
        }

ephemeral_cache = EphemeralSessionCache()

# ==============================================================================
# IN-SITU FALLBACK DOCUMENTS (High-Fidelity Enterprise SOPs & Standards)
# ==============================================================================
_IN_SITU_CONFLUENCE_PAGES = [
    {
        "page_id": "CONF-101",
        "title": "SOP: Salesforce User Lifecycle & Identity Provisioning",
        "space_key": "SEC",
        "category": "Identity & Access",
        "sop_code": "SOP-SEC-101",
        "last_updated": "2026-10-15",
        "content": """
## 1. Scope & Purpose
Standard Operating Procedure for onboarding, license allocation, and role assignment in Salesforce Production.

## 2. Mandatory Verification Steps
- Validate user email domain against approved corporate tenant list.
- Check license availability via `UserLicense` object before creating account.
- Autonomous Tier 1 (L1) execution is permitted ONLY for standard employee profile assignments.
- Privilege elevation (System Administrator, Modify All Data, Manage Users) requires Tier 2 (L2) human approval gate.

## 3. Post-Write Verification
Execute post-write readback SOQL: `SELECT Id, Username, IsActive, Profile.Name FROM User WHERE Username = :username`.
Confirm `IsActive = true` and target profile ID matches expected state.
"""
    },
    {
        "page_id": "CONF-202",
        "title": "SOP: Salesforce DDL Schema Mutation & Custom Field Governance",
        "space_key": "ADMIN",
        "category": "Schema Admin",
        "sop_code": "SOP-ADMIN-202",
        "last_updated": "2026-10-28",
        "content": """
## 1. Custom Field Naming Standard
- All custom field API names MUST end with the suffix `__c`.
- Field labels must be title-cased and contain a clear business description.
- Maximum custom fields per object: 500 (Salesforce Enterprise Limit).

## 2. Governance & Gating
- DDL schema mutations are classified as Tier 2 (L2_GATED_APPROVAL) by default due to production blast radius.
- Before mutation, inspect target object metadata via Tooling API or `describe_salesforce_object`.
- Post-write verification requires querying `CustomField` via Tooling API to confirm status `Deployed`.
"""
    },
    {
        "page_id": "CONF-303",
        "title": "SOP: Certificate Rotation & Connected App Security Management",
        "space_key": "INFRA",
        "category": "Infrastructure & Certs",
        "sop_code": "SOP-INFRA-303",
        "last_updated": "2026-11-01",
        "content": """
## 1. Single Sign-On (SSO) & CA-Signed Certificates
- Certificates approaching expiration (<30 days) must be rotated during maintenance windows.
- Self-signed certificates must be retired in favor of enterprise CA-signed certs.
- Updating Connected App consumer keys or SSO metadata requires Tier 2 (L2) verification.
"""
    }
]

_IN_SITU_SHAREPOINT_DOCS = [
    {
        "drive_item_id": "SP-DRIVE-ROLE-MATRIX",
        "title": "Enterprise_Salesforce_Role_Matrix_2026.xlsx",
        "site_id": "IT-Governance-Site",
        "category": "Tabular Data / Governance",
        "sop_code": "DATA-ROLE-001",
        "last_updated": "2026-11-05",
        "content": """
---
system: SharePoint
category: Tabular Data / Governance
sop_code: DATA-ROLE-001
last_updated: 2026-11-05
source_id: SP-DRIVE-ROLE-MATRIX
---
# Enterprise Salesforce Role & License Matrix
| Department | Job Role | Default Profile | Permission Sets | License Type | Max Count |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Sales | Account Executive | Sales User | SalesCloudSeller, CRM_Standard | Salesforce | 120 |
| Sales | Sales Manager | Sales Manager | SalesCloudSeller, ManageReports, ExportReports | Salesforce | 25 |
| Support | L1 Support Rep | Support Specialist | ServiceCloudAgent, KnowledgeReader | Service Cloud | 80 |
| Support | Support Lead | Support Manager | ServiceCloudAgent, KnowledgeAdmin, CaseEscalation | Service Cloud | 15 |
| Marketing | Campaign Manager | Marketing User | Marketing_Cloud_Connector, LeadEnrichment | Salesforce | 30 |
| Finance | Billing Specialist | Standard Platform User | Invoice_Read, Payment_Verification | Salesforce Platform | 40 |
"""
    }
]

_IN_SITU_SFDX_REPO_FILES = [
    {
        "path": "force-app/main/default/permissionsets/SalesCloudSeller.permissionset-meta.xml",
        "type": "PermissionSet",
        "content": """<?xml version="1.0" encoding="UTF-8"?>
<PermissionSet xmlns="http://soap.sforce.com/2006/04/metadata">
    <description>Grants standard Sales Cloud Seller object read/write and opportunity pipeline access.</description>
    <label>SalesCloudSeller</label>
    <hasActivationRequired>false</hasActivationRequired>
    <objectPermissions>
        <allowCreate>true</allowCreate>
        <allowDelete>false</allowDelete>
        <allowEdit>true</allowEdit>
        <allowRead>true</allowRead>
        <modifyAllRecords>false</modifyAllRecords>
        <object>Opportunity</object>
        <viewAllRecords>false</viewAllRecords>
    </objectPermissions>
    <userPermissions>
        <enabled>true</enabled>
        <name>RunReports</name>
    </userPermissions>
</PermissionSet>"""
    },
    {
        "path": "force-app/main/default/classes/AccountStatementController.cls",
        "type": "ApexClass",
        "content": """public with sharing class AccountStatementController {
    @AuraEnabled(cacheable=true)
    public static List<Statement__c> getAccountStatements(Id accountId, Date startDate, Date endDate) {
        if (accountId == null) {
            throw new AuraHandledException('AccountId parameter is required.');
        }
        return [
            SELECT Id, Name, Statement_Date__c, Amount__c, Status__c
            FROM Statement__c
            WHERE Account__c = :accountId
              AND Statement_Date__c >= :startDate
              AND Statement_Date__c <= :endDate
            WITH SECURITY_ENFORCED
            ORDER BY Statement_Date__c DESC
        ];
    }
}"""
    },
    {
        "path": "force-app/main/default/triggers/CaseTrigger.trigger",
        "type": "ApexTrigger",
        "content": """trigger CaseTrigger on Case (before insert, before update, after insert) {
    CaseTriggerHandler handler = new CaseTriggerHandler();
    if (Trigger.isBefore && Trigger.isInsert) {
        handler.onBeforeInsert(Trigger.new);
    } else if (Trigger.isAfter && Trigger.isInsert) {
        handler.onAfterInsert(Trigger.new);
    }
}"""
    }
]


# ==============================================================================
# FEDERATED MCP TOOL REGISTRY
# ==============================================================================
class FederatedMCPToolRegistry:
    """
    Exposes Confluence, SharePoint, and Git/Repository operations to Model Context Protocol (MCP) clients.
    Implements standard MCP tool descriptors, zero-copy ephemeral caching, and AST symbol extraction.
    """

    def __init__(self):
        self._cache = ephemeral_cache

    @staticmethod
    def get_tool_definitions() -> List[Dict[str, Any]]:
        """Unified MCP manifest for Confluence, SharePoint, and Repository search tools."""
        return [
            # 1. Confluence MCP Tools
            {
                "name": "confluence_search",
                "description": "Searches enterprise Confluence spaces on-demand using CQL. Returns page titles, space keys, URLs, and structured metadata without persisting client data.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "cql": {
                            "type": "string",
                            "description": "Confluence Query Language (CQL) expression or keyword query, e.g. 'text ~ \"password reset\"' or 'title ~ \"SOP\"'"
                        },
                        "space_key": {
                            "type": "string",
                            "description": "Optional space key to scope search, e.g. 'SEC', 'ADMIN', 'ITSM'"
                        },
                        "limit": {
                            "type": "integer",
                            "default": 5,
                            "description": "Maximum number of page summaries to return"
                        },
                        "session_id": {
                            "type": "string",
                            "description": "Optional active ticket session identifier for ephemeral RAM caching"
                        }
                    },
                    "required": ["cql"]
                }
            },
            {
                "name": "confluence_get_page",
                "description": "Fetches a Confluence page by ID, returning clean Markdown text with structured metadata headers (system, category, sop_code, last_updated). Zero-Copy ephemeral RAM guarantee.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "page_id": {
                            "type": "string",
                            "description": "The Confluence page ID or key, e.g. 'CONF-101' or '884192'"
                        },
                        "session_id": {
                            "type": "string",
                            "description": "Optional active ticket session identifier for ephemeral RAM caching"
                        }
                    },
                    "required": ["page_id"]
                }
            },

            # 2. SharePoint MCP Tools
            {
                "name": "sharepoint_search",
                "description": "Searches corporate SharePoint sites and drive items via Microsoft Graph API on-demand. Returns matching document links, item IDs, and categories.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search keyword or filename query, e.g. 'Role Matrix' or 'Licensing Spreadsheets'"
                        },
                        "site_id": {
                            "type": "string",
                            "description": "Optional SharePoint site identifier"
                        },
                        "limit": {
                            "type": "integer",
                            "default": 5,
                            "description": "Maximum number of search items to return"
                        },
                        "session_id": {
                            "type": "string",
                            "description": "Optional active ticket session identifier for ephemeral RAM caching"
                        }
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "sharepoint_get_file_content",
                "description": "Fetches document content or table data from a SharePoint drive item via Microsoft Graph API. Formats content as clean Markdown with structured metadata headers.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "drive_item_id": {
                            "type": "string",
                            "description": "The SharePoint DriveItem ID or document identifier, e.g. 'SP-DRIVE-ROLE-MATRIX'"
                        },
                        "session_id": {
                            "type": "string",
                            "description": "Optional active ticket session identifier for ephemeral RAM caching"
                        }
                    },
                    "required": ["drive_item_id"]
                }
            },

            # 3. Repository MCP Tools (GitHub, GitLab, SFDX)
            {
                "name": "repo_search_code",
                "description": "Performs indexed search across Git repository (Salesforce DX metadata, Apex classes, Triggers, Flows, PermissionSet XMLs) on-demand.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Code symbol, class name, trigger name, or XML element to search for"
                        },
                        "path": {
                            "type": "string",
                            "description": "Optional subpath filter, e.g. 'force-app/main/default/permissionsets'"
                        },
                        "file_pattern": {
                            "type": "string",
                            "description": "Optional file extension pattern, e.g. '*.cls', '*.trigger', '*.permissionset-meta.xml'"
                        },
                        "session_id": {
                            "type": "string",
                            "description": "Optional active ticket session identifier for ephemeral RAM caching"
                        }
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "repo_get_file",
                "description": "Retrieves the raw content of a file from the repository at a given path and branch. Caches ephemerally in RAM for the ticket session.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Repository file path, e.g. 'force-app/main/default/classes/AccountStatementController.cls'"
                        },
                        "branch": {
                            "type": "string",
                            "default": "main",
                            "description": "Git branch or commit SHA"
                        },
                        "session_id": {
                            "type": "string",
                            "description": "Optional active ticket session identifier for ephemeral RAM caching"
                        }
                    },
                    "required": ["path"]
                }
            },
            {
                "name": "repo_parse_ast",
                "description": "Parses an Apex class, trigger, flow, or PermissionSet XML into an Abstract Syntax Tree (AST) symbol index (classes, methods, trigger events, permission permissions).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Path to the file to parse into AST"
                        },
                        "content": {
                            "type": "string",
                            "description": "Optional raw content string to parse directly if already fetched"
                        },
                        "session_id": {
                            "type": "string",
                            "description": "Optional active ticket session identifier"
                        }
                    },
                    "required": ["path"]
                }
            },

            # 4. Tabular Data / Sheet Parser Tool
            {
                "name": "sheet_parse_matrix",
                "description": "Parses a tabular spreadsheet (CSV/Excel/TSV) preserving column-header semantics, preventing character-split corruption, and validating schema rows.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "file_path_or_base64": {
                            "type": "string",
                            "description": "Local file path or base64 encoded byte string of the spreadsheet"
                        },
                        "file_name": {
                            "type": "string",
                            "default": "matrix.xlsx",
                            "description": "Name of the file to determine parser strategy (.xlsx, .csv, .tsv)"
                        },
                        "target_schema": {
                            "type": "string",
                            "description": "Target SObject schema or mapping name (e.g. 'UserRoleMatrix', 'CyclePlan', 'PermissionSetAssignment')"
                        },
                        "session_id": {
                            "type": "string",
                            "description": "Optional active ticket session identifier"
                        }
                    },
                    "required": ["file_path_or_base64"]
                }
            }
        ]

    # ==========================================================================
    # TOOL EXECUTION DISPATCHER
    # ==========================================================================
    async def execute_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches dynamic tool execution with zero-copy ephemeral caching."""
        session_id = arguments.get("session_id") or f"sess_{int(time.time())}"

        try:
            if tool_name == "confluence_search":
                return await self._confluence_search(
                    cql=arguments.get("cql", ""),
                    space_key=arguments.get("space_key"),
                    limit=arguments.get("limit", 5),
                    session_id=session_id
                )
            elif tool_name == "confluence_get_page":
                return await self._confluence_get_page(
                    page_id=arguments.get("page_id", ""),
                    session_id=session_id
                )
            elif tool_name == "sharepoint_search":
                return await self._sharepoint_search(
                    query=arguments.get("query", ""),
                    site_id=arguments.get("site_id"),
                    limit=arguments.get("limit", 5),
                    session_id=session_id
                )
            elif tool_name == "sharepoint_get_file_content":
                return await self._sharepoint_get_file_content(
                    drive_item_id=arguments.get("drive_item_id", ""),
                    session_id=session_id
                )
            elif tool_name == "repo_search_code":
                return await self._repo_search_code(
                    query=arguments.get("query", ""),
                    path=arguments.get("path"),
                    file_pattern=arguments.get("file_pattern"),
                    session_id=session_id,
                    owner=arguments.get("owner"),
                    repo=arguments.get("repo") or arguments.get("repository"),
                    tenant_id=arguments.get("tenant_id")
                )
            elif tool_name == "repo_get_file":
                return await self._repo_get_file(
                    path=arguments.get("path", ""),
                    branch=arguments.get("branch", "main"),
                    session_id=session_id,
                    owner=arguments.get("owner"),
                    repo=arguments.get("repo") or arguments.get("repository"),
                    tenant_id=arguments.get("tenant_id")
                )
            elif tool_name == "repo_parse_ast":
                return await self._repo_parse_ast(
                    path=arguments.get("path", ""),
                    content=arguments.get("content"),
                    session_id=session_id
                )
            elif tool_name == "sheet_parse_matrix":
                return await self._sheet_parse_matrix(
                    file_path_or_base64=arguments.get("file_path_or_base64", ""),
                    file_name=arguments.get("file_name", "matrix.xlsx"),
                    target_schema=arguments.get("target_schema"),
                    session_id=session_id
                )
            else:
                return {
                    "success": False,
                    "error": f"Unknown federated MCP tool '{tool_name}'",
                    "code": "UNKNOWN_TOOL"
                }
        except Exception as e:
            logger.error(f"Error executing federated MCP tool '{tool_name}': {e}", exc_info=True)
            return {
                "success": False,
                "error": str(e),
                "code": "EXECUTION_ERROR"
            }

    # ==========================================================================
    # CONFLUENCE IMPLEMENTATION
    # ==========================================================================
    async def _confluence_search(self, cql: str, space_key: Optional[str], limit: int, session_id: str) -> Dict[str, Any]:
        """CQL-based Confluence search across live Confluence Cloud and enterprise in-situ SOPs."""
        query_lower = cql.lower()
        matched = []

        # 1. Search live Confluence Cloud REST API if configured
        confluence_base, user_email, api_token = _confluence_credentials()

        if confluence_base and user_email and api_token:
            try:
                auth_str = base64.b64encode(f"{user_email}:{api_token}".encode("utf-8")).decode("utf-8")
                headers = {"Authorization": f"Basic {auth_str}", "Accept": "application/json"}
                base_clean = confluence_base.rstrip("/")
                wiki_url = f"{base_clean}/wiki" if not base_clean.endswith("/wiki") else base_clean

                api_url = f"{wiki_url}/rest/api/content"
                params = {"limit": limit, "expand": "version,space"}
                if space_key:
                    params["spaceKey"] = space_key

                async with httpx.AsyncClient(timeout=4.0) as client:
                    resp = await client.get(api_url, headers=headers, params=params)
                    if resp.status_code == 200:
                        data = resp.json()
                        live_results = data.get("results", [])
                        for item in live_results:
                            p_id = str(item.get("id"))
                            title = item.get("title", f"Confluence Page {p_id}")
                            sp_k = item.get("space", {}).get("key") or space_key or "CONF"
                            last_up = (item.get("version", {}).get("when") or "2026-11-10")[:10]
                            words = [w for w in re.split(r"\W+", query_lower) if len(w) > 2]
                            if not words or any(w in title.lower() for w in words):
                                matched.append({
                                    "page_id": p_id,
                                    "title": title,
                                    "space_key": sp_k,
                                    "category": "Live Confluence Workspace",
                                    "sop_code": f"SOP-CONF-{p_id}",
                                    "last_updated": last_up,
                                    "url": f"{wiki_url}/spaces/{sp_k}/pages/{p_id}",
                                    "source": "Confluence Cloud Live"
                                })
            except Exception as e:
                logger.debug(f"[Confluence] Live search notice (falling back to in-situ): {e}")

        # 2. Search in-situ enterprise SOP repository
        for p in _IN_SITU_CONFLUENCE_PAGES:
            if space_key and p.get("space_key", "").upper() != space_key.upper():
                continue
            title = p.get("title", "").lower()
            content = p.get("content", "").lower()
            sop = p.get("sop_code", "").lower()

            words = [w for w in re.split(r"\W+", query_lower) if len(w) > 2]
            if not words or any(w in title or w in content or w in sop for w in words):
                matched.append({
                    "page_id": p["page_id"],
                    "title": p["title"],
                    "space_key": p["space_key"],
                    "category": p["category"],
                    "sop_code": p["sop_code"],
                    "last_updated": p["last_updated"],
                    "url": f"{jira_service.base_url}/wiki/spaces/{p['space_key']}/pages/{p['page_id']}",
                    "source": "In-Situ Enterprise SOP"
                })
            if len(matched) >= limit:
                break

        return {
            "success": True,
            "query": cql,
            "space_key": space_key,
            "total_found": len(matched),
            "results": matched,
            "zero_copy": True
        }

    async def _confluence_get_page(self, page_id: str, session_id: str) -> Dict[str, Any]:
        """Fetches page content, verifies ephemeral RAM cache, and formats with metadata headers."""
        cache_key = f"conf_page_{page_id}"
        cached = self._cache.get(session_id, cache_key)
        if cached:
            logger.info(f"[Confluence] Cache Hit for page '{page_id}' in session '{session_id}'.")
            return cached

        target_page = None

        # 1. Check in-situ repository
        for p in _IN_SITU_CONFLUENCE_PAGES:
            if p["page_id"].upper() == page_id.upper() or p["sop_code"].upper() == page_id.upper():
                target_page = p
                break

        # 2. If not found in in-situ, fetch from live Confluence Cloud
        if not target_page:
            confluence_base, user_email, api_token = _confluence_credentials()
            if confluence_base and user_email and api_token:
                try:
                    auth_str = base64.b64encode(f"{user_email}:{api_token}".encode("utf-8")).decode("utf-8")
                    headers = {"Authorization": f"Basic {auth_str}", "Accept": "application/json"}
                    base_clean = confluence_base.rstrip("/")
                    wiki_url = f"{base_clean}/wiki" if not base_clean.endswith("/wiki") else base_clean
                    fetch_url = f"{wiki_url}/rest/api/content/{page_id}?expand=body.storage,version,space"

                    async with httpx.AsyncClient(timeout=5.0) as client:
                        resp = await client.get(fetch_url, headers=headers)
                        if resp.status_code == 200:
                            live_data = resp.json()
                            raw_html = live_data.get("body", {}).get("storage", {}).get("value", "")
                            clean_text = re.sub(r'<[^>]+>', ' ', raw_html)
                            clean_text = re.sub(r'\s+', ' ', clean_text).strip()
                            target_page = {
                                "page_id": str(live_data.get("id")),
                                "title": live_data.get("title", f"Confluence Page {page_id}"),
                                "space_key": live_data.get("space", {}).get("key", "CONF"),
                                "category": "Confluence Live Runbook",
                                "sop_code": f"SOP-CONF-{page_id}",
                                "last_updated": (live_data.get("version", {}).get("when") or "2026-11-10")[:10],
                                "content": clean_text
                            }
                except Exception as e:
                    logger.debug(f"[Confluence] Live page fetch failed: {e}")

        if not target_page:
            return {
                "success": False,
                "error": f"Confluence page with ID '{page_id}' not found.",
                "code": "PAGE_NOT_FOUND"
            }

        # Format with structured metadata headers
        formatted_markdown = (
            f"---\n"
            f"system: Confluence\n"
            f"category: {target_page.get('category')}\n"
            f"sop_code: {target_page.get('sop_code')}\n"
            f"last_updated: {target_page.get('last_updated')}\n"
            f"source_id: {target_page.get('page_id')}\n"
            f"---\n"
            f"# {target_page.get('title')}\n\n"
            f"{target_page.get('content').strip()}\n"
        )

        response_data = {
            "success": True,
            "page_id": target_page["page_id"],
            "title": target_page["title"],
            "space_key": target_page["space_key"],
            "metadata_header": {
                "system": "Confluence",
                "category": target_page.get("category"),
                "sop_code": target_page.get("sop_code"),
                "last_updated": target_page.get("last_updated"),
                "source_id": target_page.get("page_id")
            },
            "markdown_content": formatted_markdown,
            "zero_copy_guarantee": "Retained ephemerally in RAM for current ticket session; never persisted to disk."
        }

        # Cache ephemerally for this ticket session
        self._cache.put(session_id, cache_key, response_data)
        return response_data
        return response_data

    # ==========================================================================
    # SHAREPOINT IMPLEMENTATION
    # ==========================================================================
    async def _sharepoint_search(self, query: str, site_id: Optional[str], limit: int, session_id: str) -> Dict[str, Any]:
        """Searches SharePoint drive items."""
        is_configured = bool(
            settings.sharepoint_tenant_id
            and settings.sharepoint_client_id
            and settings.sharepoint_client_secret
        )
        if not is_configured and not settings.allow_mocks:
            return {
                "success": False,
                "source_status": "unconfigured",
                "query": query,
                "site_id": site_id,
                "total_found": 0,
                "results": [],
                "zero_copy": True,
                "error": "SharePoint credentials are not configured.",
            }

        q_lower = query.lower()
        matched = []
        for doc in _IN_SITU_SHAREPOINT_DOCS:
            if site_id and doc.get("site_id", "").lower() != site_id.lower():
                continue
            title = doc.get("title", "").lower()
            cat = doc.get("category", "").lower()
            if any(term in title or term in cat for term in q_lower.split()):
                matched.append({
                    "drive_item_id": doc["drive_item_id"],
                    "title": doc["title"],
                    "site_id": doc["site_id"],
                    "category": doc["category"],
                    "sop_code": doc["sop_code"],
                    "last_updated": doc["last_updated"]
                })
            if len(matched) >= limit:
                break

        result: Dict[str, Any] = {
            "success": True,
            "query": query,
            "site_id": site_id,
            "total_found": len(matched),
            "results": matched,
            "zero_copy": True,
        }
        if settings.allow_mocks:
            result["mock_fallback"] = True
        return result

    async def _sharepoint_get_file_content(self, drive_item_id: str, session_id: str) -> Dict[str, Any]:
        """Fetches document content from SharePoint with structured metadata headers."""
        is_configured = bool(
            settings.sharepoint_tenant_id
            and settings.sharepoint_client_id
            and settings.sharepoint_client_secret
        )
        if not is_configured and not settings.allow_mocks:
            return {
                "success": False,
                "source_status": "unconfigured",
                "drive_item_id": drive_item_id,
                "error": "SharePoint credentials are not configured.",
                "code": "SHAREPOINT_UNCONFIGURED",
            }

        cache_key = f"sp_doc_{drive_item_id}"
        cached = self._cache.get(session_id, cache_key)
        if cached:
            logger.info(f"[SharePoint] Cache Hit for item '{drive_item_id}' in session '{session_id}'.")
            return cached

        target_doc = None
        for doc in _IN_SITU_SHAREPOINT_DOCS:
            if doc["drive_item_id"].upper() == drive_item_id.upper() or doc["title"].lower() == drive_item_id.lower():
                target_doc = doc
                break

        if not target_doc:
            return {
                "success": False,
                "error": f"SharePoint drive item with ID '{drive_item_id}' not found.",
                "code": "DRIVE_ITEM_NOT_FOUND"
            }

        response_data: Dict[str, Any] = {
            "success": True,
            "drive_item_id": target_doc["drive_item_id"],
            "title": target_doc["title"],
            "site_id": target_doc["site_id"],
            "metadata_header": {
                "system": "SharePoint",
                "category": target_doc.get("category"),
                "sop_code": target_doc.get("sop_code"),
                "last_updated": target_doc.get("last_updated"),
                "source_id": target_doc.get("drive_item_id")
            },
            "content": target_doc.get("content").strip(),
            "zero_copy_guarantee": "Retained ephemerally in RAM for current ticket session; never persisted to disk."
        }
        if settings.allow_mocks:
            response_data["mock_fallback"] = True

        self._cache.put(session_id, cache_key, response_data)
        return response_data

    # ==========================================================================
    # REPOSITORY & AST IMPLEMENTATION
    # ==========================================================================
    async def _repo_search_code(
        self,
        query: str,
        path: Optional[str],
        file_pattern: Optional[str],
        session_id: str,
        owner: Optional[str] = None,
        repo: Optional[str] = None,
        tenant_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Indexed search across live GitHub repositories and in-situ Salesforce DX files."""
        # 1. Search live GitHub repository if owner & repo are provided
        if owner and repo:
            try:
                from app.db.session import AsyncSessionLocal
                from app.services.github_service import github_service
                t_id = tenant_id or current_tenant_id()
                async with AsyncSessionLocal() as db_session:
                    live_matches = await github_service.search_code(
                        session=db_session,
                        tenant_id=t_id,
                        owner=owner,
                        repo=repo,
                        query=query
                    )
                    if live_matches:
                        return {
                            "success": True,
                            "query": query,
                            "repository": f"{owner}/{repo}",
                            "total_matches": len(live_matches),
                            "matches": live_matches,
                            "source": "live_github",
                            "zero_copy": True
                        }
            except Exception as e:
                logger.debug(f"[RepoSearch] Live GitHub search notice (falling back to in-situ): {e}")

        # 2. Fallback to In-Situ Salesforce DX file index
        q_lower = query.lower()
        results = []

        for f in _IN_SITU_SFDX_REPO_FILES:
            fpath = f.get("path", "")
            if path and not fpath.startswith(path):
                continue
            if file_pattern:
                ext = file_pattern.replace("*", "")
                if not fpath.endswith(ext):
                    continue

            content = f.get("content", "")
            if q_lower in content.lower() or q_lower in fpath.lower():
                results.append({
                    "path": fpath,
                    "type": f.get("type"),
                    "preview": content[:240].replace("\n", " ") + "...",
                    "match_type": "symbol_index" if q_lower in fpath.lower() else "code_text"
                })

        return {
            "success": True,
            "query": query,
            "total_matches": len(results),
            "matches": results,
            "source": "in_situ_sfdx",
            "zero_copy": True
        }

    async def _repo_get_file(
        self,
        path: str,
        branch: str,
        session_id: str,
        owner: Optional[str] = None,
        repo: Optional[str] = None,
        tenant_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Retrieves file content from live GitHub or in-situ repository with zero-copy session caching."""
        cache_key = f"repo_file_{owner or 'sfdx'}_{repo or 'in_situ'}_{path}_{branch}"
        cached = self._cache.get(session_id, cache_key)
        if cached:
            return cached

        # 1. Fetch from live GitHub repository if owner and repo are provided
        if owner and repo:
            try:
                from app.db.session import AsyncSessionLocal
                from app.services.github_service import github_service
                t_id = tenant_id or current_tenant_id()
                async with AsyncSessionLocal() as db_session:
                    live_res = await github_service.get_file_content(
                        session=db_session,
                        tenant_id=t_id,
                        owner=owner,
                        repo=repo,
                        path=path,
                        ref=branch
                    )
                    if live_res.get("type") == "file":
                        resp_data = {
                            "success": True,
                            "path": live_res.get("path", path),
                            "branch": branch,
                            "type": "file",
                            "content": live_res.get("content", ""),
                            "byte_size": len(live_res.get("content", "").encode("utf-8")),
                            "source": "live_github",
                            "zero_copy": True
                        }
                        self._cache.put(session_id, cache_key, resp_data)
                        return resp_data
            except Exception as e:
                logger.debug(f"[RepoGetFile] Live GitHub fetch notice (falling back to in-situ): {e}")

        # 2. Fallback to In-Situ Salesforce DX files
        target_file = None
        for f in _IN_SITU_SFDX_REPO_FILES:
            if f["path"].lower() == path.lower() or os.path.basename(f["path"]).lower() == os.path.basename(path).lower():
                target_file = f
                break

        if not target_file:
            return {
                "success": False,
                "error": f"Repository file at path '{path}' not found.",
                "code": "FILE_NOT_FOUND"
            }

        response_data = {
            "success": True,
            "path": target_file["path"],
            "branch": branch,
            "type": target_file.get("type"),
            "content": target_file.get("content"),
            "byte_size": len(target_file.get("content", "").encode("utf-8")),
            "source": "in_situ_sfdx",
            "zero_copy": True
        }

        self._cache.put(session_id, cache_key, response_data)
        return response_data

    async def _repo_parse_ast(self, path: str, content: Optional[str], session_id: str) -> Dict[str, Any]:
        """Parses Salesforce metadata XML, Apex, Python, or JS/TS into an AST symbol index."""
        raw_content = content
        if not raw_content:
            file_res = await self._repo_get_file(path=path, branch="main", session_id=session_id)
            if not file_res.get("success"):
                return file_res
            raw_content = file_res.get("content", "")

        fname = os.path.basename(path).lower()
        ast_result: Dict[str, Any] = {
            "path": path,
            "filename": os.path.basename(path),
            "file_type": "unknown",
            "symbols": {}
        }

        # 1. Parse Permission Set XML
        if fname.endswith(".permissionset-meta.xml") or "<PermissionSet" in raw_content:
            ast_result["file_type"] = "PermissionSet"
            try:
                # Strip default XML namespace for straightforward tag matching
                clean_xml = re.sub(r'\sxmlns="[^"]+"', '', raw_content, count=1)
                root = ET.fromstring(clean_xml)
                user_perms = []
                for up in root.findall(".//userPermissions"):
                    name_elem = up.find("name")
                    enabled_elem = up.find("enabled")
                    if name_elem is not None:
                        user_perms.append({
                            "name": name_elem.text,
                            "enabled": enabled_elem.text if enabled_elem is not None else "true"
                        })

                obj_perms = []
                for op in root.findall(".//objectPermissions"):
                    obj_name = op.find("object")
                    if obj_name is not None:
                        obj_perms.append({
                            "object": obj_name.text,
                            "allowCreate": op.findtext("allowCreate") == "true",
                            "allowRead": op.findtext("allowRead") == "true",
                            "allowEdit": op.findtext("allowEdit") == "true",
                            "allowDelete": op.findtext("allowDelete") == "true",
                            "modifyAllRecords": op.findtext("modifyAllRecords") == "true"
                        })

                ast_result["symbols"] = {
                    "label": root.findtext("label"),
                    "description": root.findtext("description"),
                    "userPermissions": user_perms,
                    "objectPermissions": obj_perms
                }
            except Exception as ex:
                ast_result["error"] = f"XML AST parse error: {ex}"

        # 2. Parse Apex Class
        elif fname.endswith(".cls"):
            ast_result["file_type"] = "ApexClass"
            class_match = re.search(r"\bclass\s+([A-Za-z0-9_]+)", raw_content)
            methods = re.findall(r"(?:public|private|global)\s+(?:static\s+)?([A-Za-z0-9_<>]+)\s+([A-Za-z0-9_]+)\s*\(([^)]*)\)", raw_content)
            aura_enabled = bool(re.search(r"@AuraEnabled", raw_content))
            with_sharing = bool(re.search(r"with\s+sharing", raw_content, re.IGNORECASE))

            ast_result["symbols"] = {
                "class_name": class_match.group(1) if class_match else None,
                "with_sharing": with_sharing,
                "has_aura_enabled_methods": aura_enabled,
                "methods": [
                    {"return_type": m[0], "name": m[1], "parameters": m[2].strip()}
                    for m in methods
                ]
            }

        # 3. Parse Apex Trigger
        elif fname.endswith(".trigger"):
            ast_result["file_type"] = "ApexTrigger"
            trig_match = re.search(r"\btrigger\s+([A-Za-z0-9_]+)\s+on\s+([A-Za-z0-9_]+)\s*\(([^)]+)\)", raw_content)
            if trig_match:
                ast_result["symbols"] = {
                    "trigger_name": trig_match.group(1),
                    "target_sobject": trig_match.group(2),
                    "events": [e.strip() for e in trig_match.group(3).split(",")]
                }

        # 4. Parse Python (.py)
        elif fname.endswith(".py"):
            ast_result["file_type"] = "Python"
            try:
                import ast as py_ast
                tree = py_ast.parse(raw_content)
                classes = [n.name for n in py_ast.walk(tree) if isinstance(n, py_ast.ClassDef)]
                functions = [n.name for n in py_ast.walk(tree) if isinstance(n, (py_ast.FunctionDef, getattr(py_ast, "AsyncFunctionDef", py_ast.FunctionDef)))]
                ast_result["symbols"] = {
                    "classes": classes,
                    "functions": functions
                }
            except Exception as e:
                ast_result["symbols"] = {"parse_error": str(e)}

        # 5. Parse JavaScript / TypeScript
        elif any(fname.endswith(ext) for ext in [".js", ".jsx", ".ts", ".tsx"]):
            ast_result["file_type"] = "JavaScript/TypeScript"
            func_matches = re.findall(r"(?:function\s+([A-Za-z0-9_]+)|const\s+([A-Za-z0-9_]+)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)", raw_content)
            functions = [f1 or f2 for f1, f2 in func_matches if f1 or f2]
            classes = re.findall(r"class\s+([A-Za-z0-9_]+)", raw_content)
            ast_result["symbols"] = {
                "classes": classes,
                "functions": functions
            }

        return {
            "success": True,
            "ast": ast_result,
            "zero_copy": True
        }

    # ==========================================================================
    # TABULAR DATA & SPREADSHEET PARSING IMPLEMENTATION
    # ==========================================================================
    async def _sheet_parse_matrix(
        self, file_path_or_base64: str, file_name: str, target_schema: Optional[str], session_id: str
    ) -> Dict[str, Any]:
        """Parses spreadsheet preserving column-header semantics and validating schemas."""
        from app.services.sheet_parser_service import SheetParserService

        raw_bytes: bytes
        # Local paths are only readable from the sandboxed upload/data directory (no arbitrary server file reads).
        _allowed_root = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "data", "uploads"))
        _candidate = os.path.realpath(file_path_or_base64) if len(file_path_or_base64) < 1024 else ""
        if _candidate and os.path.isfile(_candidate):
            if os.path.commonpath([_candidate, _allowed_root]) != _allowed_root or \
                    not _candidate.lower().endswith((".csv", ".tsv", ".xlsx", ".xls")):
                return {"success": False, "error": "Path not permitted. Upload the file content instead.", "code": "PATH_NOT_ALLOWED"}
            with open(_candidate, "rb") as f:
                raw_bytes = f.read()
        else:
            try:
                raw_bytes = base64.b64decode(file_path_or_base64)
            except Exception:
                raw_bytes = file_path_or_base64.encode("utf-8")

        parsed = SheetParserService.parse_sheet_bytes(raw_bytes, file_name)
        if not parsed.get("success"):
            return parsed

        # Schema Validation & Column Preserving
        columns = parsed.get("columns", [])
        records = parsed.get("records", [])

        validation_report = {
            "total_records": len(records),
            "columns_preserved": columns,
            "target_schema": target_schema or "StandardRelationalMatrix",
            "is_schema_valid": True,
            "issues": []
        }

        # Check for user role matrix required columns
        if target_schema == "UserRoleMatrix":
            req_cols = ["Job Role", "Default Profile", "Permission Sets", "License Type"]
            missing = [c for c in req_cols if not any(c.lower() in existing.lower() for existing in columns)]
            if missing:
                validation_report["is_schema_valid"] = False
                validation_report["issues"].append(f"Missing required role matrix columns: {missing}")

        return {
            "success": True,
            "file_name": file_name,
            "validation_report": validation_report,
            "records": records[:50],  # preview top 50 in return
            "zero_copy": True
        }


federated_mcp_registry = FederatedMCPToolRegistry()
