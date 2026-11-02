from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any

class JiraIssueCreateRequest(BaseModel):
    summary: str = Field(..., description="Summary / Title of the Jira issue")
    description: str = Field(..., description="Detailed description of the issue")
    project_key: Optional[str] = Field(default="KAN", description="Jira project key e.g. KAN, DEEP, NRUC")
    issue_type: str = Field(default="Task", description="Issue type (e.g. Bug, Task, Incident, Story)")
    priority: str = Field(default="Medium", description="Priority level (e.g. Critical, High, Medium, Low)")
    customer: Optional[str] = Field(default="Internal", description="Associated Customer Organization")
    custom_fields: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Additional custom fields for Jira")

class JiraIssueUpdateRequest(BaseModel):
    summary: Optional[str] = None
    description: Optional[str] = None
    priority: Optional[str] = None
    assignee_account_id: Optional[str] = None
    custom_fields: Optional[Dict[str, Any]] = None

class JiraCommentRequest(BaseModel):
    comment: str = Field(..., description="Comment text to post on the Jira issue")

class JiraTransitionRequest(BaseModel):
    transition_id: Optional[str] = None
    target_status: Optional[str] = Field(None, description="Target status name (e.g. 'In Progress', 'Resolved', 'Done')")

class JiraWebhookEvent(BaseModel):
    webhookEvent: str = Field(..., description="Event name e.g. jira:issue_created, jira:issue_updated")
    timestamp: int
    issue: Dict[str, Any]
    user: Optional[Dict[str, Any]] = None
    changelog: Optional[Dict[str, Any]] = None

class NormalizedTicket(BaseModel):
    id: str
    key: str
    title: str
    description: str
    status: str
    priority: str
    issue_type: str
    assignee: Optional[str] = "Unassigned"
    customer: Optional[str] = "Enterprise Tenant"
    source: str = "Jira Webhook"
    created_at: str
    updated_at: str
    jira_url: Optional[str] = None
