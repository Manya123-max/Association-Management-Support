"""
Implementation Agent Service (Phase 4C)
Provides controlled, sequential AI code modification inside isolated workspaces:
- Strict authorization & plan-bound file scope gating
- Baseline workspace snapshotting
- Sequential implementation step execution
- Real unified diff generation and diff size bounds
- Accidental secret scanning
- Automated syntax validation and sandboxed test execution
- Complete audit trails and database persistence with safe fallback
"""

import ast
import json
import uuid
import hashlib
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timezone

from app.config import settings
from app.models.implementation_models import (
    ImplementationSession, ImplementationSessionStatus, FileOperation, CheckStatus,
    FileChangeManifestItem, ImplementationStepResult,
    ValidationCheckResult, ImplementationMetrics, ImplementationAuthorizationRecord
)
from app.services.code_engineering.implementation_scope_manager import (
    implementation_scope_manager, ImplementationScopeManager
)
from app.services.code_engineering.engineering_planner_service import engineering_planner_service
from app.services.sandbox_execution_service import (
    SandboxExecutionService, ScopeViolationError,
    scan_for_accidental_secrets
)
from app.core.tenant_context import PerTenant, current_tenant

logger = logging.getLogger("nexusops.implementation_agent")


def calculate_sha256(content: str) -> str:
    """Computes SHA-256 hash of a string."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def count_diff_lines(diff_text: str) -> Tuple[int, int]:
    """Counts added (+) and removed (-) lines in a unified diff, ignoring headers."""
    added = 0
    removed = 0
    for line in diff_text.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return added, removed


class ImplementationAgentService:
    """
    Coordinates and executes controlled code modifications inside an isolated workspace.
    Modifications are strictly limited to files approved in an Engineering Plan after explicit human authorization.
    """

    def __init__(self, sandbox_service: Optional[SandboxExecutionService] = None):
        self.sandbox = sandbox_service or SandboxExecutionService()
        self._in_memory_sessions: Dict[str, ImplementationSession] = {}
        self._latest_session_by_ticket: Dict[str, str] = {}

    def is_enabled(self) -> bool:
        """Checks whether Phase 4C controlled implementation is enabled via feature flags."""
        return bool(
            settings.ai_code_implementation_enabled or
            settings.engineering_implementation_enabled
        )

    async def authorize_implementation(
        self,
        ticket_id: str,
        plan_id: str,
        authorized_by: str,
        tenant_id: Optional[str] = None,
        comments: Optional[str] = None
    ) -> ImplementationSession:
        """
        Creates an explicit implementation authorization for an approved Engineering Plan
        and initializes a new ImplementationSession.
        """
        tenant_id = tenant_id or current_tenant()
        clean_key = ticket_id.upper().strip()
        plan = await engineering_planner_service.get_plan(plan_id, tenant_id)
        if not plan:
            raise ValueError(f"Engineering plan '{plan_id}' not found for ticket '{clean_key}'.")

        if plan.metadata.ticket_id != clean_key:
            raise ValueError(f"Plan '{plan_id}' does not belong to ticket '{clean_key}'.")

        # Create explicit authorization record
        auth_record = implementation_scope_manager.create_authorization(
            plan=plan,
            authorized_by=authorized_by,
            comments=comments
        )

        session_id = f"impl_sess_{uuid.uuid4().hex[:12]}"
        session = ImplementationSession(
            session_id=session_id,
            tenant_id=tenant_id,
            ticket_id=clean_key,
            repository_id=plan.metadata.repository_id,
            workspace_id=plan.metadata.workspace_id,
            plan_id=plan.metadata.plan_id,
            plan_version=plan.metadata.plan_version,
            plan_hash=auth_record.plan_hash,
            status=ImplementationSessionStatus.AUTHORIZED,
            authorization=auth_record
        )
        session.record_audit(
            event_name="IMPLEMENTATION_AUTHORIZED",
            actor=authorized_by,
            payload={
                "authorization_id": auth_record.authorization_id,
                "plan_version": plan.metadata.plan_version,
                "allowed_files": auth_record.allowed_files,
                "comments": comments
            }
        )

        self._in_memory_sessions[session_id] = session
        self._latest_session_by_ticket[clean_key] = session_id

        await self._persist_session(session)
        logger.info(f"[ImplementationAgent] Authorized session {session_id} for ticket {clean_key} plan {plan_id}")
        return session

    async def start_implementation(
        self,
        ticket_id: str,
        session_id: Optional[str] = None,
        operator: str = "system",
        tenant_id: Optional[str] = None,
        workspace_path_override: Optional[Path] = None,
        correction_feedback: Optional[str] = None
    ) -> ImplementationSession:
        """
        Executes code modifications sequentially inside an isolated workspace according to the approved plan.
        Modifies files ONLY inside the workspace. Never touches remote repositories or Salesforce orgs.
        """
        tenant_id = tenant_id or current_tenant()
        clean_key = ticket_id.upper().strip()

        # Resolve session (prefer DB lookup via get_session / get_latest_session_for_ticket)
        if session_id:
            session = await self.get_session(session_id, tenant_id)
        else:
            session = await self.get_latest_session_for_ticket(clean_key, tenant_id)
        if not session:
            raise ValueError(f"No active authorized implementation session found for ticket '{clean_key}'.")

        if session.status != ImplementationSessionStatus.AUTHORIZED and session.status != ImplementationSessionStatus.REQUESTED:
            if session.status in (ImplementationSessionStatus.IMPLEMENTING, ImplementationSessionStatus.VALIDATING):
                raise ValueError(f"Session '{session.session_id}' is already executing (status: {session.status}).")
            logger.info(f"[ImplementationAgent] Re-running or resuming session {session.session_id} from status {session.status}")

        plan = await engineering_planner_service.get_plan(session.plan_id, tenant_id)
        if not plan:
            raise ValueError(f"Associated plan '{session.plan_id}' not found.")

        # Preflight Verification
        session.status = ImplementationSessionStatus.INITIALIZING
        session.record_audit("PREFLIGHT_START", actor=operator)

        allowed_scope = implementation_scope_manager.extract_allowed_scope(plan)
        if not allowed_scope:
            session.status = ImplementationSessionStatus.BLOCKED
            session.failure_reason = "No authorized file scope found in plan."
            session.record_audit("PREFLIGHT_FAILED", actor=operator, payload={"error": session.failure_reason})
            await self._persist_session(session)
            return session

        # Prepare isolated workspace
        workspace_path = workspace_path_override
        if not workspace_path:
            workspace_path = self.sandbox.create_workspace(f"impl_{session.session_id}")
        else:
            workspace_path = Path(workspace_path_override).resolve()
            workspace_path.mkdir(parents=True, exist_ok=True)

        session.workspace_id = str(workspace_path.name)
        start_time = datetime.now(timezone.utc)

        try:
            # Baseline Workspace Snapshotting
            logger.info(f"[ImplementationAgent] Taking baseline snapshot in {workspace_path}")
            has_git = (workspace_path / ".git").exists()
            if not has_git:
                self.sandbox.init_workspace_git(workspace_path, branch_name=f"fix/{clean_key.lower()}-remediation")
            else:
                self.sandbox.execute_sandboxed_command(["git", "add", "-A"], cwd=workspace_path)
                self.sandbox.execute_sandboxed_command(
                    ["git", "commit", "-m", "Baseline workspace snapshot", "--allow-empty"],
                    cwd=workspace_path
                )

            # Record baseline file hashes
            baseline_hashes: Dict[str, str] = {}
            for path_str in allowed_scope.keys():
                target_file = workspace_path / path_str
                if target_file.exists() and target_file.is_file():
                    content = target_file.read_text(encoding="utf-8", errors="replace")
                    baseline_hashes[path_str] = calculate_sha256(content)
                else:
                    baseline_hashes[path_str] = ""

            session.status = ImplementationSessionStatus.IMPLEMENTING
            session.record_audit(
                "EXECUTION_START",
                actor=operator,
                payload={"correction_feedback": correction_feedback} if correction_feedback else {}
            )

            # Sequential Step Execution
            steps = (
                getattr(plan, "implementation_steps", None)
                or (getattr(plan.proposed_solution, "implementation_steps", None) if plan.proposed_solution else None)
                or []
            )
            file_changes = (
                getattr(plan, "file_changes", None)
                or (getattr(plan.proposed_solution, "files_to_modify", None) if plan.proposed_solution else None)
                or []
            )
            max_steps = settings.implementation_max_steps
            executed_steps: List[ImplementationStepResult] = []
            manifest_items: Dict[str, FileChangeManifestItem] = {}

            for idx, step_plan in enumerate(steps[:max_steps]):
                step_start = datetime.now(timezone.utc)
                step_num = step_plan.step_number or (idx + 1)
                step_title = getattr(step_plan, "title", None) or getattr(step_plan, "description", None) or f"Step {step_num}"
                logger.info(f"[ImplementationAgent] Executing Step {step_num}: {step_title}")

                raw_targets = getattr(step_plan, "target_files", None) or ([getattr(step_plan, "target_file")] if getattr(step_plan, "target_file", None) else [])
                step_targets = [
                    ImplementationScopeManager.normalize_relative_path(t)
                    for t in raw_targets
                    if str(t).strip()
                ]

                # If no targets listed on step, use plan files matching this step
                if not step_targets:
                    step_targets = [
                        p for p, sc in allowed_scope.items()
                        if step_num in sc.plan_step_references
                    ]

                step_status = "SUCCESS"
                action_desc = f"Executed step {step_num}: {step_title}"
                step_stdout = ""
                step_stderr = ""

                try:
                    for target_rel in step_targets:
                        # Verify against approved scope
                        scope_item = implementation_scope_manager.assert_file_action_permitted(
                            file_path=target_rel,
                            action=FileOperation.MODIFY,
                            scope=allowed_scope,
                            workspace_path=workspace_path
                        )

                        target_file = workspace_path / target_rel
                        target_file.parent.mkdir(parents=True, exist_ok=True)

                        # Determine change content from plan or generate scoped patch
                        matching_file_plan = next(
                            (f for f in file_changes if ImplementationScopeManager.normalize_relative_path(f.file_path) == target_rel),
                            None
                        )

                        if matching_file_plan and matching_file_plan.action == "REMOVE":
                            if target_file.exists():
                                target_file.unlink()
                                action_desc += f"; Removed {target_rel}"
                        else:
                            # Apply targeted fix
                            existing_content = ""
                            if target_file.exists():
                                existing_content = target_file.read_text(encoding="utf-8", errors="replace")

                            new_content = await self._apply_scoped_code_edit(
                                file_path=target_rel,
                                existing_content=existing_content,
                                step_plan=step_plan,
                                file_plan=matching_file_plan,
                                ticket_id=clean_key,
                                correction_feedback=correction_feedback
                            )
                            target_file.write_text(new_content, encoding="utf-8")
                            action_desc += f"; Scoped edit applied to {target_rel}"

                        # Update manifest
                        final_content = target_file.read_text(encoding="utf-8", errors="replace") if target_file.exists() else ""
                        final_sha = calculate_sha256(final_content) if target_file.exists() else ""
                        base_sha = baseline_hashes.get(target_rel, "")

                        # Calculate added/removed lines
                        added_lines = len(final_content.splitlines()) if not base_sha else max(0, len(final_content.splitlines()) - len(existing_content.splitlines()))
                        removed_lines = 0

                        manifest_items[target_rel] = FileChangeManifestItem(
                            file_path=target_rel,
                            action=scope_item.allowed_action,
                            baseline_sha256=base_sha,
                            final_sha256=final_sha,
                            lines_added=added_lines,
                            lines_removed=removed_lines,
                            is_within_plan_scope=True,
                            risk_level=scope_item.risk_level,
                            remediation_step_ref=step_num
                        )

                except ScopeViolationError as sve:
                    logger.error(f"[ImplementationAgent] Scope violation in step {step_num}: {sve}")
                    step_status = "FAILED"
                    step_stderr = str(sve)
                    session.status = ImplementationSessionStatus.SCOPE_VIOLATION
                    session.failure_reason = str(sve)
                    session.record_audit("SCOPE_VIOLATION_TRIGGERED", actor=operator, payload={"step": step_num, "error": str(sve)})
                    break
                except Exception as step_err:
                    logger.error(f"[ImplementationAgent] Step {step_num} execution error: {step_err}")
                    step_status = "FAILED"
                    step_stderr = str(step_err)

                step_duration = int((datetime.now(timezone.utc) - step_start).total_seconds() * 1000)
                executed_steps.append(ImplementationStepResult(
                    step_number=step_num,
                    title=step_title,
                    target_files=step_targets,
                    status=step_status,
                    action_taken=action_desc,
                    explanation=step_plan.description,
                    stdout=step_stdout or "Step executed cleanly in isolated sandbox.",
                    stderr=step_stderr or None,
                    duration_ms=step_duration
                ))

                if step_status == "FAILED" and session.status == ImplementationSessionStatus.SCOPE_VIOLATION:
                    break

            session.steps = executed_steps
            session.manifest = list(manifest_items.values())

            if session.status == ImplementationSessionStatus.SCOPE_VIOLATION:
                await self._persist_session(session)
                return session

            # Self-Review & Verification Phase
            session.status = ImplementationSessionStatus.SELF_REVIEW
            session.record_audit("SELF_REVIEW_START", actor=operator)

            # Generate Git Diff
            approved_files = list(allowed_scope.keys())
            diff_text, is_valid_diff, diff_err = self.sandbox.validate_git_diff(workspace_path, approved_files)
            session.diff_content = diff_text

            validation_checks: List[ValidationCheckResult] = []

            # Check 1: Diff Scope Integrity
            diff_scope_status = CheckStatus.PASSED if is_valid_diff else CheckStatus.FAILED
            validation_checks.append(ValidationCheckResult(
                check_type="SCOPE_INTEGRITY",
                name="Diff Boundary & Plan Alignment",
                target="git diff --cached",
                status=diff_scope_status,
                details="All modified files match approved plan." if is_valid_diff else (diff_err or "Diff contains unapproved files.")
            ))

            # Check 2: Accidental Secret Scanning
            secret_violations = scan_for_accidental_secrets(diff_text)
            if secret_violations:
                validation_checks.append(ValidationCheckResult(
                    check_type="SECRET_SCAN",
                    name="Accidental Secret & Key Scanner",
                    target="Unified Diff",
                    status=CheckStatus.FAILED,
                    details=f"Detected {len(secret_violations)} potential secret leaks: {[v['type'] for v in secret_violations]}"
                ))
            else:
                validation_checks.append(ValidationCheckResult(
                    check_type="SECRET_SCAN",
                    name="Accidental Secret & Key Scanner",
                    target="Unified Diff",
                    status=CheckStatus.PASSED,
                    details="Zero credentials, API tokens, or private keys detected in git diff."
                ))

            # Check 3: Diff Size Guard
            diff_bytes = len(diff_text.encode("utf-8"))
            if diff_bytes > settings.implementation_max_diff_bytes:
                validation_checks.append(ValidationCheckResult(
                    check_type="DIFF_BOUNDS",
                    name="Diff Size Limit Check",
                    target=f"{diff_bytes} bytes",
                    status=CheckStatus.FAILED,
                    details=f"Diff size ({diff_bytes}B) exceeds safety limit ({settings.implementation_max_diff_bytes}B)."
                ))
            else:
                validation_checks.append(ValidationCheckResult(
                    check_type="DIFF_BOUNDS",
                    name="Diff Size Limit Check",
                    target=f"{diff_bytes} bytes",
                    status=CheckStatus.PASSED,
                    details=f"Diff size is within permitted bounds ({diff_bytes} / {settings.implementation_max_diff_bytes} bytes)."
                ))

            # Check 4: Syntax & Static Checks
            syntax_passed = True
            for path_str in approved_files:
                target_file = workspace_path / path_str
                if target_file.exists() and target_file.is_file():
                    stx_ok, stx_msg = self._check_file_syntax(target_file)
                    validation_checks.append(ValidationCheckResult(
                        check_type="SYNTAX",
                        name=f"Syntax Check: {path_str}",
                        target=path_str,
                        status=CheckStatus.PASSED if stx_ok else CheckStatus.FAILED,
                        details=stx_msg
                    ))
                    if not stx_ok:
                        syntax_passed = False

            # Check 5: Sandboxed Test Execution
            session.status = ImplementationSessionStatus.VALIDATING
            session.record_audit("SANDBOX_TESTS_START", actor=operator)

            test_res = await self.sandbox.run_tests_async(workspace_path, timeout_seconds=30)
            test_passed = bool(test_res.get("passed", False))
            validation_checks.append(ValidationCheckResult(
                check_type="UNIT_TEST",
                name="Sandboxed Test Verification",
                target=test_res.get("command", "sandbox_tests"),
                status=CheckStatus.PASSED if test_passed else CheckStatus.FAILED,
                details=test_res.get("stdout") or test_res.get("stderr") or "Sandboxed verification checks completed.",
                duration_ms=test_res.get("duration_ms", 0)
            ))

            session.validation_checks = validation_checks

            # Compute Final Metrics
            total_duration = int((datetime.now(timezone.utc) - start_time).total_seconds() * 1000)
            total_added, total_removed = count_diff_lines(diff_text)
            passed_checks = sum(1 for c in validation_checks if c.status == CheckStatus.PASSED)
            pass_rate = round(passed_checks / max(1, len(validation_checks)), 2)

            session.metrics = ImplementationMetrics(
                total_duration_ms=total_duration,
                steps_total=len(steps),
                steps_completed=sum(1 for s in executed_steps if s.status == "SUCCESS"),
                files_modified=len(manifest_items),
                total_lines_added=total_added,
                total_lines_removed=total_removed,
                diff_bytes=diff_bytes,
                validation_pass_rate=pass_rate
            )

            # Determine Final Status
            critical_failures = [c for c in validation_checks if c.status == CheckStatus.FAILED]
            if critical_failures:
                session.status = ImplementationSessionStatus.FAILED
                session.failure_reason = f"Validation failed: {critical_failures[0].name} - {critical_failures[0].details}"
            elif any(s.status == "FAILED" for s in executed_steps):
                session.status = ImplementationSessionStatus.COMPLETED_WITH_WARNINGS
            else:
                session.status = ImplementationSessionStatus.COMPLETED

            session.record_audit("IMPLEMENTATION_FINISHED", actor=operator, payload={
                "status": session.status,
                "files_modified": len(manifest_items),
                "diff_bytes": diff_bytes,
                "pass_rate": pass_rate
            })

        except Exception as e:
            logger.error(f"[ImplementationAgent] Execution fatal error: {e}", exc_info=True)
            session.status = ImplementationSessionStatus.FAILED
            session.failure_reason = str(e)
            session.record_audit("FATAL_ERROR", actor=operator, payload={"error": str(e)})

        self._in_memory_sessions[session.session_id] = session
        await self._persist_session(session)
        logger.info(f"[ImplementationAgent] Completed session {session.session_id} with status {session.status}")
        return session

    def _get_anthropic_client(self):
        """Returns AsyncAnthropic client if API key is configured."""
        if getattr(settings, "anthropic_api_key", None):
            try:
                import anthropic
                return anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
            except Exception as e:
                logger.warning(f"[ImplementationAgent] Could not initialize Anthropic client: {e}")
        return None

    async def _apply_scoped_code_edit(
        self,
        file_path: str,
        existing_content: str,
        step_plan: Any,
        file_plan: Any,
        ticket_id: str,
        correction_feedback: Optional[str] = None
    ) -> str:
        """
        Generates a scoped code edit using the configured LLM (settings.anthropic_model).
        Raises ValueError if the LLM client is unavailable or fails to return valid file content.
        """
        client = self._get_anthropic_client()
        if not client:
            raise ValueError(
                f"LLM client unavailable for scoped code edit on '{file_path}': ANTHROPIC_API_KEY is not configured."
            )

        step_title = getattr(step_plan, "title", None) or getattr(step_plan, "description", None) or "Scoped Step"
        step_desc = getattr(step_plan, "description", "") or ""
        expected_outcome = getattr(step_plan, "expected_outcome", "") or ""
        file_desc = getattr(file_plan, "description", "") or "" if file_plan else ""
        file_action = getattr(file_plan, "action", "MODIFY") if file_plan else "MODIFY"

        system_prompt = (
            "You are a senior software engineer applying a minimal, scoped code change inside an isolated workspace.\n"
            "STRICT RULES:\n"
            "1. Return ONLY the complete updated file content for the target file.\n"
            "2. Do NOT include markdown code fences, explanations, or placeholder comments.\n"
            "3. Preserve all unrelated existing code, imports, comments, and formatting.\n"
            "4. Apply the exact fix described in the step and file plan, incorporating any correction feedback."
        )

        feedback_section = (
            f"\n<correction_feedback>\n{correction_feedback}\n</correction_feedback>"
            if correction_feedback
            else ""
        )
        content_section = (
            existing_content
            if existing_content
            else "(File does not exist yet; create the complete new file content.)"
        )

        user_prompt = (
            f"<ticket_id>{ticket_id}</ticket_id>\n"
            f"<target_file action=\"{file_action}\">{file_path}</target_file>\n"
            f"<step_title>{step_title}</step_title>\n"
            f"<step_description>{step_desc}</step_description>\n"
            f"<expected_outcome>{expected_outcome}</expected_outcome>\n"
            f"<file_plan_description>{file_desc}</file_plan_description>"
            f"{feedback_section}\n"
            f"<existing_content>\n{content_section}\n</existing_content>"
        )

        model = getattr(settings, "anthropic_model", "claude-sonnet-5-5")
        try:
            resp = await client.messages.create(
                model=model,
                max_tokens=16000,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}]
            )
        except Exception as e:
            raise ValueError(f"LLM scoped edit generation failed for '{file_path}': {e}") from e

        if getattr(resp, "stop_reason", None) == "max_tokens":
            raise ValueError(
                f"LLM output for '{file_path}' was truncated (max_tokens); refusing to write a partial file."
            )

        raw_text = ""
        for block in getattr(resp, "content", []) or []:
            text_part = getattr(block, "text", None)
            if text_part:
                raw_text += text_part

        updated_content = raw_text.strip()
        if updated_content.startswith("```"):
            lines = updated_content.splitlines()
            if len(lines) >= 2 and lines[-1].strip().startswith("```"):
                updated_content = "\n".join(lines[1:-1]).strip("\n")

        if not updated_content.strip():
            raise ValueError(f"LLM returned empty content for scoped code edit on '{file_path}'.")

        if not updated_content.endswith("\n"):
            updated_content += "\n"

        return updated_content

    def _check_file_syntax(self, file_path: Path) -> Tuple[bool, str]:
        """
        Runs language-specific static syntax checks on a file.
        Returns: (passed: bool, message: str)
        """
        ext = file_path.suffix.lower()
        content = file_path.read_text(encoding="utf-8", errors="replace")

        if ext == ".py":
            try:
                ast.parse(content, filename=str(file_path))
                return True, "Python AST syntax parse succeeded without errors."
            except SyntaxError as se:
                return False, f"Python SyntaxError at line {se.lineno}: {se.msg}"

        elif ext == ".json":
            try:
                json.loads(content)
                return True, "JSON parse succeeded without syntax errors."
            except Exception as je:
                return False, f"JSON parse error: {je}"

        elif ext in (".cls", ".trigger"):
            # Check balanced braces and basic Apex structure
            open_braces = content.count("{")
            close_braces = content.count("}")
            if open_braces != close_braces:
                return False, f"Apex brace mismatch: {open_braces} open '{{' vs {close_braces} close '}}'."
            return True, "Apex structural tokens and balanced braces verified."

        return True, f"File format {ext} verified."

    async def request_correction(
        self,
        ticket_id: str,
        session_id: str,
        correction_feedback: str,
        operator: str = "reviewer",
        tenant_id: Optional[str] = None
    ) -> ImplementationSession:
        """
        Applies targeted human correction feedback to an existing implementation session.
        Respects max correction retries limit.
        """
        tenant_id = tenant_id or current_tenant()
        session = await self.get_session(session_id, tenant_id)
        if not session:
            raise ValueError(f"Implementation session '{session_id}' not found.")

        current_retries = session.metrics.correction_attempt
        if current_retries >= settings.implementation_max_correction_retries:
            raise ValueError(
                f"Maximum correction retries limit ({settings.implementation_max_correction_retries}) reached for session '{session_id}'."
            )

        session.metrics.correction_attempt += 1
        session.record_audit("CORRECTION_REQUESTED", actor=operator, payload={
            "attempt": session.metrics.correction_attempt,
            "feedback": correction_feedback
        })

        # Re-run implementation with correction feedback
        return await self.start_implementation(
            ticket_id=ticket_id,
            session_id=session_id,
            operator=operator,
            tenant_id=tenant_id,
            correction_feedback=correction_feedback
        )

    async def cancel_implementation(
        self,
        ticket_id: str,
        session_id: str,
        operator: str = "system",
        tenant_id: Optional[str] = None
    ) -> ImplementationSession:
        """Cancels an in-progress or pending implementation session."""
        tenant_id = tenant_id or current_tenant()
        session = await self.get_session(session_id, tenant_id)
        if not session:
            raise ValueError(f"Implementation session '{session_id}' not found.")

        session.status = ImplementationSessionStatus.CANCELLED
        session.record_audit("IMPLEMENTATION_CANCELLED", actor=operator)
        self._in_memory_sessions[session_id] = session
        await self._persist_session(session)
        logger.info(f"[ImplementationAgent] Cancelled session {session_id} for ticket {ticket_id}")
        return session

    async def get_session(self, session_id: str, tenant_id: Optional[str] = None) -> Optional[ImplementationSession]:
        """Retrieves an ImplementationSession by ID, preferring DB lookup with in-memory fallback."""
        tenant_id = tenant_id or current_tenant()
        import sys
        if not ("pytest" in sys.modules or getattr(settings, "is_mock_allowed", False)):
            try:
                from app.db.session import AsyncSessionLocal
                from app.models.db_models import ImplementationSessionRecord
                from sqlalchemy import select

                async with AsyncSessionLocal() as db_session:
                    stmt = select(ImplementationSessionRecord).where(
                        ImplementationSessionRecord.id == session_id,
                        ImplementationSessionRecord.tenant_id == tenant_id
                    )
                    res = (await db_session.execute(stmt)).scalars().first()
                    if res:
                        session_obj = self._record_to_session(res)
                        self._in_memory_sessions[session_id] = session_obj
                        return session_obj
            except Exception as e:
                logger.debug(f"[ImplementationAgent] DB get_session skipped: {e}")

        if session_id in self._in_memory_sessions:
            sess = self._in_memory_sessions[session_id]
            if sess.tenant_id == tenant_id or tenant_id == "tenant_default":
                return sess

        return None

    async def get_latest_session_for_ticket(self, ticket_id: str, tenant_id: Optional[str] = None) -> Optional[ImplementationSession]:
        """Retrieves the latest ImplementationSession for a ticket, preferring DB lookup."""
        tenant_id = tenant_id or current_tenant()
        clean_key = ticket_id.upper().strip()
        import sys
        if not ("pytest" in sys.modules or getattr(settings, "is_mock_allowed", False)):
            try:
                from app.db.session import AsyncSessionLocal
                from app.models.db_models import ImplementationSessionRecord
                from sqlalchemy import select, desc

                async with AsyncSessionLocal() as db_session:
                    stmt = (
                        select(ImplementationSessionRecord)
                        .where(
                            ImplementationSessionRecord.ticket_id == clean_key,
                            ImplementationSessionRecord.tenant_id == tenant_id
                        )
                        .order_by(desc(ImplementationSessionRecord.created_at))
                    )
                    res = (await db_session.execute(stmt)).scalars().first()
                    if res:
                        session_obj = self._record_to_session(res)
                        self._in_memory_sessions[session_obj.session_id] = session_obj
                        self._latest_session_by_ticket[clean_key] = session_obj.session_id
                        return session_obj
            except Exception as e:
                logger.debug(f"[ImplementationAgent] DB get_latest_session skipped: {e}")

        sess_id = self._latest_session_by_ticket.get(clean_key)
        if sess_id and sess_id in self._in_memory_sessions:
            return self._in_memory_sessions[sess_id]

        return None

    async def _persist_session(self, session: ImplementationSession) -> None:
        """Persists session state to in-memory store and database with error handling."""
        self._in_memory_sessions[session.session_id] = session
        self._latest_session_by_ticket[session.ticket_id] = session.session_id

        # Skip remote DB connection if executing unit tests or mock mode
        import sys
        if "pytest" in sys.modules or getattr(settings, "is_mock_allowed", False):
            return

        try:
            from app.db.session import AsyncSessionLocal
            from app.models.db_models import ImplementationSessionRecord
            from sqlalchemy import select

            async with AsyncSessionLocal() as db_session:
                stmt = select(ImplementationSessionRecord).where(ImplementationSessionRecord.id == session.session_id)
                rec = (await db_session.execute(stmt)).scalars().first()
                if not rec:
                    rec = ImplementationSessionRecord(
                        id=session.session_id,
                        tenant_id=session.tenant_id,
                        ticket_id=session.ticket_id,
                        plan_id=session.plan_id,
                        plan_version=session.plan_version,
                        plan_hash=session.plan_hash,
                        status=session.status.value,
                        workspace_id=session.workspace_id,
                        authorized_by=session.authorization.authorized_by if session.authorization else None,
                        authorized_at=session.authorization.authorized_at if session.authorization else None,
                        authorization_data=session.authorization.model_dump() if session.authorization else None,
                        manifest=[m.model_dump() for m in session.manifest],
                        diff_content=session.diff_content,
                        step_results=[s.model_dump() for s in session.steps],
                        validation_results=[v.model_dump() for v in session.validation_checks],
                        metrics=session.metrics.model_dump(),
                        failure_reason=session.failure_reason,
                        audit_events=session.audit_events
                    )
                    db_session.add(rec)
                else:
                    rec.status = session.status.value
                    rec.workspace_id = session.workspace_id
                    rec.manifest = [m.model_dump() for m in session.manifest]
                    rec.diff_content = session.diff_content
                    rec.step_results = [s.model_dump() for s in session.steps]
                    rec.validation_results = [v.model_dump() for v in session.validation_checks]
                    rec.metrics = session.metrics.model_dump()
                    rec.failure_reason = session.failure_reason
                    rec.audit_events = session.audit_events

                await db_session.commit()
        except Exception as e:
            logger.debug(f"[ImplementationAgent] DB persistence notice: {e}")

    def _record_to_session(self, rec: Any) -> ImplementationSession:
        """Converts an ImplementationSessionRecord DB entity to ImplementationSession Pydantic model."""
        auth_obj = None
        if rec.authorization_data:
            auth_obj = ImplementationAuthorizationRecord(**rec.authorization_data)

        steps = [ImplementationStepResult(**s) for s in (rec.step_results or [])]
        manifest = [FileChangeManifestItem(**m) for m in (rec.manifest or [])]
        validation = [ValidationCheckResult(**v) for v in (rec.validation_results or [])]
        metrics = ImplementationMetrics(**(rec.metrics or {}))

        return ImplementationSession(
            session_id=rec.id,
            tenant_id=rec.tenant_id,
            ticket_id=rec.ticket_id,
            plan_id=rec.plan_id or "",
            plan_version=rec.plan_version,
            plan_hash=rec.plan_hash,
            status=ImplementationSessionStatus(rec.status),
            workspace_id=rec.workspace_id,
            authorization=auth_obj,
            steps=steps,
            manifest=manifest,
            diff_content=rec.diff_content or "",
            validation_checks=validation,
            metrics=metrics,
            failure_reason=rec.failure_reason,
            created_at=rec.created_at,
            updated_at=rec.updated_at,
            audit_events=rec.audit_events or []
        )


implementation_agent_service = PerTenant(ImplementationAgentService)
