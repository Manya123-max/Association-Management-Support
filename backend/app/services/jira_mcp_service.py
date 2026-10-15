import logging
from typing import Dict, Any, List
from app.services.jira_service import jira_service
from app.models.ticket import JiraIssueCreateRequest

logger = logging.getLogger("jira_mcp")
logger.setLevel(logging.INFO)

class JiraMCPToolRegistry:
    """
    Exposes Jira REST API tools to Model Context Protocol (MCP) compatible AI Agent clients.
    Implements standard MCP tool descriptors and dynamic execution dispatch.
    """
    
    @staticmethod
    def get_tool_definitions() -> List[Dict[str, Any]]:
        """Return MCP Tool Manifest for Agent Tool Calling."""
        return [
            {
                "name": "jira_get_issue",
                "description": "Fetch details of a specific Jira issue by issue key (e.g. JIRA-1024). Returns summary, status, priority, and description.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "issue_key": {
                            "type": "string",
                            "description": "The Jira issue key, e.g., JIRA-1024"
                        }
                    },
                    "required": ["issue_key"]
                }
            },
            {
                "name": "jira_search_issues",
                "description": "Search Jira issues using JQL (Jira Query Language). Returns matching issues.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "jql": {
                            "type": "string",
                            "description": "JQL query string, e.g. 'project = JIRA AND priority = Critical'"
                        },
                        "max_results": {
                            "type": "integer",
                            "default": 10,
                            "description": "Maximum number of issues to return"
                        }
                    }
                }
            },
            {
                "name": "jira_create_issue",
                "description": "Create a new Jira issue with summary, description, priority, and issue type.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "summary": {"type": "string", "description": "Issue summary/title"},
                        "description": {"type": "string", "description": "Detailed problem description"},
                        "priority": {"type": "string", "default": "High", "enum": ["Critical", "High", "Medium", "Low"]},
                        "issue_type": {"type": "string", "default": "Incident", "enum": ["Incident", "Bug", "Task", "Story"]}
                    },
                    "required": ["summary", "description"]
                }
            },
            {
                "name": "jira_add_comment",
                "description": "Add an operational diagnostic or resolution comment to a Jira issue.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "issue_key": {"type": "string", "description": "Jira issue key e.g. JIRA-1024"},
                        "comment": {"type": "string", "description": "Comment text detailing analysis or fix result"}
                    },
                    "required": ["issue_key", "comment"]
                }
            },
            {
                "name": "jira_transition_issue",
                "description": "Transition a Jira issue to a new status (e.g. 'In Progress', 'Resolved', 'Done').",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "issue_key": {"type": "string", "description": "Jira issue key e.g. JIRA-1024"},
                        "target_status": {"type": "string", "description": "Target workflow status name e.g. 'Resolved'"}
                    },
                    "required": ["issue_key", "target_status"]
                }
            },
            {
                "name": "jira_list_attachments",
                "description": "Returns metadata for all files attached to a Jira issue (filename, id, MIME type, size).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "issue_key": {"type": "string", "description": "Jira issue key e.g. DEEP-2"}
                    },
                    "required": ["issue_key"]
                }
            },
            {
                "name": "jira_get_attachment",
                "description": "Downloads an attachment, extracts parsed text (XLSX, CSV, PDF, TXT), sanitizes log output, and truncates safely.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "issue_key": {"type": "string", "description": "Jira issue key e.g. DEEP-2"},
                        "attachment_id": {"type": "string", "description": "Attachment ID or filename"},
                        "max_chars": {"type": "integer", "default": 20000, "description": "Maximum characters of parsed text to return"}
                    },
                    "required": ["issue_key", "attachment_id"]
                }
            },
            {
                "name": "jira_list_projects",
                "description": "List all Jira projects accessible by the service account (returns project key, id, name, type).",
                "parameters": {
                    "type": "object",
                    "properties": {}
                }
            },
            {
                "name": "jira_add_attachment",
                "description": "Uploads an execution report file or diagnostic text summary to a Jira issue.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "issue_key": {"type": "string", "description": "Jira issue key e.g. DEEP-2"},
                        "file_path_or_text": {"type": "string", "description": "File path on disk or raw text payload"},
                        "filename": {"type": "string", "default": "agent_execution_summary.txt", "description": "Filename for attached report"}
                    },
                    "required": ["issue_key", "file_path_or_text"]
                }
            },
            {
                "name": "jira_update_issue",
                "description": "Updates an existing Jira issue's fields (summary, description, custom fields) and optionally transitions the workflow status via transition_id.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "issue_key": {"type": "string", "description": "Jira issue key e.g. JIRA-1024 or KAN-6"},
                        "fields": {"type": "object", "description": "Dictionary of fields to update, e.g. {'summary': 'Updated Title', 'description': 'Updated Desc'}"},
                        "transition_id": {"type": "string", "description": "Optional workflow transition ID to execute"}
                    },
                    "required": ["issue_key", "fields"]
                }
            }
        ]

    @staticmethod
    async def execute_tool(tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatch tool execution requested by AI Agent."""
        logger.info(f"Executing MCP Tool '{tool_name}' with args: {arguments}")
        
        try:
            if tool_name == "jira_list_projects":
                projects = await jira_service.get_projects()
                return {"success": True, "projects": projects}

            elif tool_name == "jira_get_issue":

                issue_key = arguments.get("issue_key")
                result = await jira_service.get_issue(issue_key)
                return {"success": True, "result": result}
                
            elif tool_name == "jira_search_issues":
                jql = arguments.get("jql")
                max_results = arguments.get("max_results", 10)
                result = await jira_service.search_issues(jql, max_results)
                return {"success": True, "result": result}
                
            elif tool_name == "jira_create_issue":
                req = JiraIssueCreateRequest(
                    summary=arguments.get("summary"),
                    description=arguments.get("description"),
                    priority=arguments.get("priority", "High"),
                    issue_type=arguments.get("issue_type", "Incident")
                )
                result = await jira_service.create_issue(req)
                return {"success": True, "result": result}
                
            elif tool_name == "jira_add_comment":
                issue_key = arguments.get("issue_key")
                comment = arguments.get("comment")
                result = await jira_service.add_comment(issue_key, comment)
                return {"success": True, "result": result}
                
            elif tool_name == "jira_transition_issue":
                issue_key = arguments.get("issue_key")
                target_status = arguments.get("target_status")
                result = await jira_service.transition_issue(issue_key, target_status)
                return {"success": True, "result": result}

            elif tool_name == "jira_list_attachments":
                issue_key = arguments.get("issue_key")
                attachments = await jira_service.list_attachments(issue_key)
                return {"success": True, "issue_key": issue_key, "count": len(attachments), "attachments": attachments}

            elif tool_name == "jira_get_attachment":
                issue_key = arguments.get("issue_key")
                att_id = arguments.get("attachment_id")
                max_chars = arguments.get("max_chars", 20000)
                return await jira_service.get_attachment(issue_key, att_id, max_chars=max_chars)

            elif tool_name == "jira_add_attachment":
                issue_key = arguments.get("issue_key")
                payload = arguments.get("file_path_or_text")
                filename = arguments.get("filename", "agent_execution_summary.txt")
                return await jira_service.add_attachment(issue_key, payload, filename=filename)

            elif tool_name == "jira_update_issue":
                issue_key = arguments.get("issue_key")
                fields = arguments.get("fields", {})
                transition_id = arguments.get("transition_id")
                result = await jira_service.update_issue(issue_key=issue_key, fields=fields, transition_id=transition_id)
                return {"success": True, "result": result}
                
            else:
                return {"success": False, "error": f"Unknown MCP tool '{tool_name}'"}
                
        except Exception as e:
            logger.error(f"MCP Tool execution error ({tool_name}): {e}")
            return {"success": False, "error": str(e)}

jira_mcp_registry = JiraMCPToolRegistry()
