"""
Models for the approver directory.

Nothing here names a person or a company: every approver is resolved at runtime from the
Salesforce org and Jira account that are connected right now.
"""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ConnectionIdentity(BaseModel):
    """Identifies which Salesforce org and Jira account are connected at this moment."""

    salesforce_org_id: Optional[str] = None
    salesforce_instance: Optional[str] = None
    jira_site: Optional[str] = None
    jira_account_id: Optional[str] = None
    fingerprint: str = Field(description="Stable hash of the above; changes when either connection changes")
    salesforce_connected: bool = False
    jira_connected: bool = False


class Approver(BaseModel):
    """One person who may approve, as found in the connected systems."""

    name: str
    email: Optional[str] = None
    level: int = Field(default=1, description="1 = project/org administrator, 2 = higher authority (manager or role parent)")
    source: str = Field(description="Where this person came from, e.g. jira_project_admin, salesforce_system_administrator")
    source_detail: Optional[str] = None
    salesforce_user_id: Optional[str] = None
    jira_account_id: Optional[str] = None
    is_contactable: bool = Field(default=False, description="True when a usable email address was found")

    @property
    def key(self) -> str:
        return (self.email or "").lower() or f"{self.source}:{self.name.lower()}"


class ApproverDirectory(BaseModel):
    """The approvers available for one Jira project under the current connections."""

    jira_project_key: Optional[str] = None
    identity: ConnectionIdentity
    approvers: List[Approver] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    resolved_at: float = 0.0

    def by_level(self, level: int) -> List[Approver]:
        return [a for a in self.approvers if a.level == level]

    def contactable(self, level: Optional[int] = None) -> List[Approver]:
        items = self.approvers if level is None else self.by_level(level)
        return [a for a in items if a.is_contactable]

    def summary(self) -> Dict[str, Any]:
        return {
            "jira_project_key": self.jira_project_key,
            "connection": self.identity.model_dump(),
            "total": len(self.approvers),
            "contactable": len(self.contactable()),
            "level_1": len(self.by_level(1)),
            "level_2": len(self.by_level(2)),
            "warnings": self.warnings,
        }
