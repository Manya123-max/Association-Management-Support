from typing import List, Optional, Literal
from pydantic import BaseModel, Field

class AccessRequest(BaseModel):
    family: Literal[
        "create_user",
        "reactivate_user",
        "deactivate_user",
        "add_permission_set",
        "remove_permission_set",
        "change_profile",
        "change_role",
        "field_access",
        "password_help",
        "problem_report",
        "other"
    ] = Field(default="other", description="Classified ticket request family")
    
    user_email: Optional[str] = Field(default=None, description="Target or new user email address")
    username: Optional[str] = Field(default=None, description="Target or new user Salesforce username")
    first_name: Optional[str] = Field(default=None, description="User first name")
    last_name: Optional[str] = Field(default=None, description="User last name")
    profile: Optional[str] = Field(default=None, description="Requested profile name e.g. Standard User")
    role: Optional[str] = Field(default=None, description="Requested Salesforce role name")
    permission_sets_add: List[str] = Field(default_factory=list, description="List of permission set names/labels to assign")
    permission_sets_remove: List[str] = Field(default_factory=list, description="List of permission set names/labels to remove")
    object_name: Optional[str] = Field(default=None, description="Salesforce object for a field-level access request, e.g. Account")
    field_name: Optional[str] = Field(default=None, description="Field for a field-level access request, e.g. Rating")
    field_access_level: Optional[str] = Field(default=None, description="Requested field access: Read or Edit")
    copy_access_from: Optional[str] = Field(default=None, description="Reference user email/username to copy access from")
    environment: Optional[str] = Field(default="sandbox", description="Target environment e.g. sandbox or production")
    approver_email: Optional[str] = Field(default=None, description="Email of authorized approver")
    confidence: float = Field(default=1.0, description="Extraction confidence score (0.0 to 1.0)")
    ambiguities: List[str] = Field(default_factory=list, description="Short questions for the requester about anything unclear or conflicting that could change what should be done")
    missing_fields: List[str] = Field(default_factory=list, description="Required fields missing from the ticket payload")
