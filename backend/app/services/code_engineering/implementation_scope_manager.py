"""
Implementation Scope Manager (Phase 4C)
Provides strict scope boundary enforcement, canonical path normalization,
sensitive file defense, and distinct implementation authorization gating.
"""

import os
import re
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple, Set
from datetime import datetime, timezone
import uuid

from app.models.engineering_plan_models import EngineeringPlan, PlanStatus
from app.models.implementation_models import (
    AllowedFileScope, FileOperation, ImplementationAuthorizationRecord, utc_now
)
from app.services.sandbox_execution_service import SandboxSecurityError, ScopeViolationError

logger = logging.getLogger("nexusops.implementation_scope")

# Sensitive file patterns that must never be modified by AI code implementation
SENSITIVE_PATTERNS = [
    r"(?i)\.env(\..+)?$",
    r"(?i)^\.git(/|\\|$)",
    r"(?i)^\.github/workflows(/|\\|$)",
    r"(?i)credentials?(\.json|\.ya?ml|\.txt)?$",
    r"(?i)secrets?(\.json|\.ya?ml|\.txt)?$",
    r"(?i)id_rsa",
    r"(?i)\.pem$",
    r"(?i)\.key$",
    r"(?i)alembic/versions/",
    r"(?i)migrations/",
    r"(?i)app/core/auth\.py$",
    r"(?i)app/services/policy\.py$",
    r"(?i)backend/app/config\.py$"
]


class ImplementationScopeManager:
    """
    Manages and strictly enforces the boundary of files and operations permitted during AI code implementation.
    """

    @staticmethod
    def normalize_relative_path(path_str: str) -> str:
        """
        Normalizes a relative path:
        - Replaces backslashes with forward slashes
        - Strips leading and trailing slashes and './'
        - Resolves redundant dots
        - Validates that path does not escape using '../'
        """
        if not path_str or not str(path_str).strip():
            raise SandboxSecurityError("Empty or whitespace file path provided.")

        clean = str(path_str).strip().replace("\\", "/")
        # Disallow absolute paths
        if clean.startswith("/") or re.match(r"^[a-zA-Z]:", clean):
            raise SandboxSecurityError(f"Absolute paths are forbidden: '{path_str}'")

        # Disallow path traversal
        parts = clean.split("/")
        resolved_parts = []
        for part in parts:
            if part in ("", "."):
                continue
            if part == "..":
                raise SandboxSecurityError(f"Path traversal detected in path: '{path_str}'")
            resolved_parts.append(part)

        normalized = "/".join(resolved_parts)
        if not normalized:
            raise SandboxSecurityError(f"Invalid path resulting in empty relative path: '{path_str}'")
        return normalized

    @classmethod
    def is_sensitive_path(cls, path_str: str) -> bool:
        """Checks if a normalized path matches any sensitive file patterns."""
        norm = path_str.replace("\\", "/")
        for pattern in SENSITIVE_PATTERNS:
            if re.search(pattern, norm):
                return True
        return False

    @classmethod
    def extract_allowed_scope(cls, plan: EngineeringPlan) -> Dict[str, AllowedFileScope]:
        """
        Extracts authorized file scope from an approved EngineeringPlan.
        Returns a dictionary mapping normalized file paths to AllowedFileScope objects.
        """
        allowed: Dict[str, AllowedFileScope] = {}
        if not plan or not plan.proposed_solution:
            return allowed

        file_items = (
            getattr(plan, "file_changes", None)
            or (getattr(plan.proposed_solution, "files_to_modify", None) if plan.proposed_solution else None)
            or []
        )
        steps = (
            getattr(plan, "implementation_steps", None)
            or (getattr(plan.proposed_solution, "implementation_steps", None) if plan.proposed_solution else None)
            or []
        )

        for item in file_items:
            raw_path = item.file_path
            try:
                norm_path = cls.normalize_relative_path(raw_path)
            except SandboxSecurityError as se:
                logger.warning(f"[ScopeManager] Skipping invalid plan file '{raw_path}': {se}")
                continue

            # Determine operation
            action_str = str(item.action).upper()
            if "CREATE" in action_str or "ADD" in action_str:
                op = FileOperation.CREATE
            elif "REMOVE" in action_str or "DELETE" in action_str:
                op = FileOperation.REMOVE
            else:
                op = FileOperation.MODIFY

            sensitive = cls.is_sensitive_path(norm_path)

            # Find matching step numbers
            matching_steps = []
            for st in steps:
                step_targets = getattr(st, "target_files", None) or ([getattr(st, "target_file")] if getattr(st, "target_file", None) else [])
                if any(norm_path in str(f).replace("\\", "/") for f in step_targets):
                    matching_steps.append(st.step_number)

            allowed[norm_path] = AllowedFileScope(
                file_path=raw_path,
                canonical_path=norm_path,
                allowed_action=op,
                risk_level=item.risk_level.value if hasattr(item.risk_level, "value") else str(item.risk_level),
                is_sensitive=sensitive,
                plan_step_references=matching_steps
            )

        return allowed

    @classmethod
    def create_authorization(
        cls,
        plan: EngineeringPlan,
        authorized_by: str,
        comments: Optional[str] = None
    ) -> ImplementationAuthorizationRecord:
        """
        Creates an explicit implementation authorization record for an approved plan.
        Raises ValueError if plan is not APPROVED or has no valid solution files.
        """
        status_val = getattr(plan.metadata, "plan_status", None) or getattr(plan.metadata, "status", None)
        status_str = status_val.value if hasattr(status_val, "value") else str(status_val)
        if status_str.upper() != PlanStatus.APPROVED.value:
            raise ValueError(
                f"Cannot authorize implementation: Plan '{plan.metadata.plan_id}' status is "
                f"'{status_str}', but must be 'APPROVED'."
            )

        scope = cls.extract_allowed_scope(plan)
        if not scope:
            raise ValueError(f"Cannot authorize implementation: Plan '{plan.metadata.plan_id}' has no valid files to modify.")

        # Ensure no sensitive files are in scope
        sensitive_files = [path for path, s in scope.items() if s.is_sensitive]
        if sensitive_files:
            raise SandboxSecurityError(
                f"Security violation: Plan contains sensitive system files that cannot be modified: {sensitive_files}"
            )

        plan_hash = plan.metadata.plan_hash
        if not plan_hash and hasattr(plan, "compute_plan_hash"):
            plan_hash = plan.compute_plan_hash()
        plan_hash = plan_hash or "unhashed_plan"

        auth_record = ImplementationAuthorizationRecord(
            authorization_id=f"auth_{uuid.uuid4().hex[:12]}",
            ticket_id=plan.metadata.ticket_id,
            tenant_id=plan.metadata.tenant_id,
            plan_id=plan.metadata.plan_id,
            plan_version=plan.metadata.plan_version,
            plan_hash=plan_hash,
            authorized_by=authorized_by,
            authorized_at=utc_now(),
            allowed_files=list(scope.keys()),
            comments=comments or "Explicit human authorization for isolated workspace code modification."
        )
        logger.info(f"[ScopeManager] Granted implementation authorization {auth_record.authorization_id} for plan {plan.metadata.plan_id}")
        return auth_record

    @classmethod
    def assert_file_action_permitted(
        cls,
        file_path: str,
        action: FileOperation,
        scope: Dict[str, AllowedFileScope],
        workspace_path: Optional[Path] = None
    ) -> AllowedFileScope:
        """
        Verifies that a file operation is strictly permitted within the approved scope.
        Raises ScopeViolationError or SandboxSecurityError on violation.
        """
        norm_path = cls.normalize_relative_path(file_path)

        if cls.is_sensitive_path(norm_path):
            raise SandboxSecurityError(
                f"Security breach: Access to sensitive file '{norm_path}' is strictly blocked."
            )

        if workspace_path:
            target = workspace_path / norm_path
            resolved_target = target.resolve()
            resolved_ws = workspace_path.resolve()
            try:
                resolved_target.relative_to(resolved_ws)
            except ValueError:
                raise SandboxSecurityError(
                    f"Path traversal detected: Target '{norm_path}' escapes workspace boundary."
                )

        if norm_path not in scope:
            raise ScopeViolationError(
                f"Plan scope breach: File '{norm_path}' is not in the approved files list: {sorted(list(scope.keys()))}"
            )

        scope_item = scope[norm_path]
        if scope_item.is_sensitive:
            raise SandboxSecurityError(
                f"Security violation: File '{norm_path}' is marked sensitive and immutable."
            )

        # Allow READ on any in-scope file regardless of allowed_action
        if action == FileOperation.READ:
            return scope_item

        # Action checking
        if action == FileOperation.REMOVE and scope_item.allowed_action != FileOperation.REMOVE:
            raise ScopeViolationError(
                f"Scope violation: REMOVE action not permitted for '{norm_path}'. Allowed action: {scope_item.allowed_action}"
            )
        if action == FileOperation.CREATE and scope_item.allowed_action not in (FileOperation.CREATE, FileOperation.MODIFY):
            raise ScopeViolationError(
                f"Scope violation: CREATE action not permitted for '{norm_path}'. Allowed action: {scope_item.allowed_action}"
            )

        return scope_item


implementation_scope_manager = ImplementationScopeManager()
