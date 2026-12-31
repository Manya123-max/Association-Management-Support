"""
Sandbox Execution Service (Phase 5)
Provides isolated, approval-controlled workspace execution for repository code modifications.

Security Guarantees:
1. Isolated Workspaces: Each execution runs in a disposable workspace scratch directory.
2. Command Allowlists: Only strictly approved binaries (git, python, pytest, npm, node, ruff, pip) are permitted.
3. Path Traversal Defense: Every file target is verified to stay strictly inside the workspace boundary.
4. Credential Sanitization: Production environment variables and secrets are stripped from subprocess environments.
5. Scope Enforcement: Git diff is strictly validated against the approved plan files; unauthorized file edits abort execution.
6. Execution Timeouts: Subprocesses are terminated if they exceed configured timeouts (default 60s).
7. Guaranteed Cleanup: Temporary workspaces are always cleaned up in finally blocks.
"""

import asyncio
import os
import re
import stat
import shutil
import subprocess
import tempfile
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.config import settings
from app.models.db_models import CodeExecutionTask, GitHubRepository
from app.services.approval_store import approval_store

logger = logging.getLogger("nexusops.sandbox")

# Command Allowlist
ALLOWED_COMMANDS = {"git", "python", "python3", "pytest", "npm", "node", "ruff", "pip"}

# Dangerous patterns to block in command arguments
DISALLOWED_PATTERNS = [
    "sudo", "curl", "wget", "rm -rf /", "mkfs", "chmod -R 777",
    "bash -i", "/dev/tcp", "nc ", "netcat", "eval("
]

# Safe environment variables allowed in subprocesses
SAFE_ENV_VARS = {
    "PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP",
    "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "VIRTUAL_ENV", "LANG",
    "LC_ALL", "PYTHONPATH"
}

# Base directory for disposable workspaces
DEFAULT_SANDBOX_BASE = Path("backend/data/scratch/sandboxes").resolve()


class SandboxSecurityError(Exception):
    """Raised when an unauthorized command, path traversal, or policy breach is detected."""
    pass


class ExecutionTimeoutError(Exception):
    """Raised when a sandboxed execution exceeds the permitted timeout."""
    pass


class ScopeViolationError(Exception):
    """Raised when generated changes modify files outside the approved plan."""
    pass


class SecretLeakPreventedError(SandboxSecurityError):
    """Raised when accidental credentials, tokens, or private keys are detected in code diff."""
    pass


class VerificationFailureError(Exception):
    """Raised when pre-push verification tests or lint checks fail."""
    pass


# Accidental secret detection patterns
SECRET_PATTERNS = [
    (r"-----BEGIN[ A-Z0-9_-]*PRIVATE KEY-----", "Private Key"),
    (r"AKIA[0-9A-Z]{16}", "AWS Access Key ID"),
    (r"(?i)aws_secret_access_key\s*[:=]\s*['\"][a-zA-Z0-9/+=]{40}['\"]", "AWS Secret Access Key"),
    (r"gh[ps]_[0-9a-zA-Z]{36}", "GitHub Token"),
    (r"github_pat_[0-9a-zA-Z_]{82}", "GitHub Personal Access Token"),
    (r"xox[baprs]-[0-9a-zA-Z]{10,48}", "Slack Token"),
    (r"(?i)(api[_-]?key|auth[_-]?token|client[_-]?secret|password|passwd|secret[_-]?key)\s*[:=]\s*['\"][a-zA-Z0-9_\-\.+=/]{16,}['\"]", "High-Entropy Secret/Key"),
]


def scan_for_accidental_secrets(diff_text: str) -> List[Dict[str, str]]:
    """
    Scans additions in a git diff for accidental leaks of secrets, tokens, or private keys.
    Returns a list of detected violations with masked previews.
    """
    violations = []
    if not diff_text:
        return violations

    for line in diff_text.splitlines():
        # Only check added lines, skip diff headers
        if line.startswith("+") and not line.startswith("+++"):
            code_line = line[1:].strip()
            for pattern, desc in SECRET_PATTERNS:
                if re.search(pattern, code_line):
                    masked = code_line[:10] + "..." + code_line[-4:] if len(code_line) > 14 else "***MASKED***"
                    violations.append({
                        "type": desc,
                        "preview": masked
                    })
    return violations


class SandboxExecutionService:
    def __init__(self, base_sandbox_dir: Optional[Any] = None):
        self.base_dir = Path(base_sandbox_dir) if base_sandbox_dir else DEFAULT_SANDBOX_BASE
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def sanitize_environment(self, custom_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        """
        Strips all production secrets, API tokens, database URLs, and credentials.
        Returns a minimal, safe environment for subprocess execution.
        """
        clean_env = {}
        for key, val in os.environ.items():
            if key.upper() in SAFE_ENV_VARS:
                clean_env[key] = val

        # Ensure Python unbuffered output
        clean_env["PYTHONUNBUFFERED"] = "1"
        clean_env["PYTHONDONTWRITEBYTECODE"] = "1"

        if custom_env:
            for k, v in custom_env.items():
                if not any(secret_kw in k.upper() for secret_kw in ["SECRET", "TOKEN", "KEY", "PASS", "AUTH", "DATABASE", "PROXY", "CREDENTIAL"]):
                    clean_env[k] = v

        return clean_env

    def validate_command(self, cmd: List[str]) -> List[str]:
        """Validate command binary against ALLOWED_COMMANDS and block dangerous arguments."""
        if not cmd:
            raise SandboxSecurityError("Empty command list provided.")

        binary = Path(cmd[0]).name.lower()
        if binary.endswith(".exe"):
            binary = binary[:-4]

        if binary not in ALLOWED_COMMANDS:
            raise SandboxSecurityError(
                f"Execution blocked: Binary '{binary}' is not in the sandbox allowlist {sorted(list(ALLOWED_COMMANDS))}."
            )

        cmd_str = " ".join(cmd)
        for pattern in DISALLOWED_PATTERNS:
            if pattern in cmd_str:
                raise SandboxSecurityError(f"Execution blocked: Command contains disallowed pattern '{pattern}'.")
        return list(cmd)

    def is_isolation_ready(self) -> bool:
        """Return True only when an isolated container runner (--network=none, non-root) is enabled."""
        return str(getattr(settings, "sandbox_runner_mode", "disabled")).strip().lower() == "docker"

    def build_isolated_container_command(
        self,
        cmd: List[str],
        cwd: Path,
        clean_env: Optional[Dict[str, str]] = None,
        image: Optional[str] = None,
    ) -> List[str]:
        """Build a hardened non-root, no-network Docker container invocation for sandbox execution."""
        validated = self.validate_command(cmd)
        env_map = clean_env if clean_env is not None else self.sanitize_environment()
        img = image or getattr(settings, "sandbox_runner_image", "python:3.11-slim")
        docker_cmd = [
            "docker", "run", "--rm",
            "--network=none",
            "--user", "65534:65534",
            "--cap-drop=ALL",
            "--security-opt", "no-new-privileges:true",
            "--pids-limit=64",
            "--memory=512m",
            "-v", f"{cwd.resolve()}:/workspace",
            "-w", "/workspace",
        ]
        for k, v in env_map.items():
            if not any(secret_kw in k.upper() for secret_kw in ["SECRET", "TOKEN", "KEY", "PASS", "AUTH", "DATABASE", "PROXY", "CREDENTIAL"]):
                docker_cmd.extend(["-e", f"{k}={v}"])
        docker_cmd.append(img)
        docker_cmd.extend(validated)
        return docker_cmd

    def assert_path_within_workspace(self, target_path: Path, workspace_path: Path) -> Path:
        """
        Validates that target_path resolves strictly within workspace_path.
        Blocks path traversal attacks (e.g., ../../etc/passwd).
        """
        resolved_workspace = workspace_path.resolve()
        resolved_target = target_path.resolve()
        try:
            resolved_target.relative_to(resolved_workspace)
        except ValueError:
            raise SandboxSecurityError(
                f"Path traversal detected: Target '{target_path}' escapes workspace '{workspace_path}'"
            )
        return resolved_target

    def _validate_sandbox_path(self, workspace_path: Path, relative_or_target_path: Any) -> Path:
        """Helper alias to validate that a path does not escape the workspace (Linux & Windows)."""
        import ntpath
        import posixpath

        rel_str = str(relative_or_target_path).strip()
        if (ntpath.isabs(rel_str) or posixpath.isabs(rel_str)) and not os.path.isabs(rel_str):
            raise SandboxSecurityError(
                f"Path traversal detected: Target '{relative_or_target_path}' uses a foreign absolute path outside workspace '{workspace_path}'"
            )
        if os.path.isabs(rel_str):
            target = Path(rel_str)
        else:
            target = workspace_path / rel_str
        return self.assert_path_within_workspace(target, workspace_path)

    def _force_remove_tree(self, path: Path):
        """Forces removal of a directory tree, resetting read-only bits if necessary."""
        def _onerror(func, p, _):
            try:
                os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
                func(p)
            except Exception as _exc:
                logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/sandbox_execution_service.py', 232, _exc)

        if path.exists():
            shutil.rmtree(path, onerror=_onerror)

    def create_workspace(self, task_id: str) -> Path:
        """Creates a dedicated disposable workspace directory."""
        workspace = (self.base_dir / f"sandbox_{task_id}").resolve()
        if workspace.exists():
            self._force_remove_tree(workspace)
        workspace.mkdir(parents=True, exist_ok=True)
        logger.info(f"[Sandbox] Created disposable workspace at {workspace}")
        return workspace

    def cleanup_workspace(self, workspace_path: Path):
        """Safely and thoroughly cleans up the workspace directory."""
        if workspace_path and workspace_path.exists():
            try:
                self._force_remove_tree(workspace_path)
                logger.info(f"[Sandbox] Cleaned up workspace at {workspace_path}")
            except Exception as e:
                logger.warning(f"[Sandbox] Failed to completely remove {workspace_path}: {e}")

    def execute_sandboxed_command(
        self,
        cmd: List[str],
        cwd: Path,
        timeout_seconds: int = 60,
        env_overrides: Optional[Dict[str, str]] = None,
        askpass_env: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Executes a single command under strict allowlist, timeout, and environment restrictions.
        """
        self.validate_command(cmd)
        clean_env = self.sanitize_environment(env_overrides)
        if askpass_env:
            clean_env.update(askpass_env)

        redacted_cmd = " ".join(re.sub(r"://[^@\s]+@", "://***MASKED***@", str(a)) for a in cmd)
        logger.info(f"[Sandbox] Executing: {redacted_cmd} in {cwd} (Timeout: {timeout_seconds}s)")
        start_time = datetime.now(timezone.utc)

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=timeout_seconds,
                env=clean_env,
                shell=False
            )
            duration_ms = int((datetime.now(timezone.utc) - start_time).total_seconds() * 1000)
            return {
                "success": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": proc.stdout,
                "stderr": proc.stderr,
                "duration_ms": duration_ms
            }
        except subprocess.TimeoutExpired as e:
            logger.error(f"[Sandbox] Execution timed out after {timeout_seconds}s: {cmd}")
            raise ExecutionTimeoutError(
                f"Command '{' '.join(cmd)}' exceeded execution timeout limit of {timeout_seconds}s."
            ) from e
        except Exception as e:
            logger.error(f"[Sandbox] Execution failed: {e}")
            raise

    async def execute_sandboxed_command_async(
        self,
        cmd: List[str],
        cwd: Path,
        timeout_seconds: int = 60,
        env_overrides: Optional[Dict[str, str]] = None,
        askpass_env: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Async wrapper running execute_sandboxed_command off the event loop."""
        return await asyncio.to_thread(
            self.execute_sandboxed_command,
            cmd,
            cwd,
            timeout_seconds,
            env_overrides,
            askpass_env,
        )

    async def run_tests_async(
        self,
        workspace_path: Path,
        test_command: Optional[List[str]] = None,
        timeout_seconds: int = 120,
    ) -> Dict[str, Any]:
        """Async wrapper running run_sandbox_tests off the event loop."""
        return await asyncio.to_thread(self.run_sandbox_tests, workspace_path, test_command, timeout_seconds)

    def init_workspace_git(self, workspace_path: Path, branch_name: str):
        """Initializes a local git repository in the workspace for tracking changes."""
        self.execute_sandboxed_command(["git", "init"], cwd=workspace_path)
        self.execute_sandboxed_command(["git", "config", "user.name", "AMS-CodeEngineeringAgent"], cwd=workspace_path)
        self.execute_sandboxed_command(["git", "config", "user.email", "agent@ams.internal"], cwd=workspace_path)
        self.execute_sandboxed_command(["git", "checkout", "-b", branch_name], cwd=workspace_path)

    def apply_approved_patch(
        self,
        workspace_path: Path,
        changes: List[Dict[str, Any]],
        approved_files: List[str]
    ) -> List[str]:
        """
        Applies code changes strictly to the approved files.
        Rejects any modification targeting an unapproved file.
        """
        normalized_approved = {os.path.normpath(f).replace("\\", "/") for f in approved_files}
        modified = []

        for change in changes:
            rel_path = change.get("file_path") or change.get("path")
            if not rel_path:
                continue

            norm_rel = os.path.normpath(rel_path).replace("\\", "/")
            if norm_rel not in normalized_approved:
                raise ScopeViolationError(
                    f"Plan scope breach: File '{rel_path}' is not in the approved files list: {list(normalized_approved)}"
                )

            target_file = workspace_path / rel_path
            self.assert_path_within_workspace(target_file, workspace_path)

            target_file.parent.mkdir(parents=True, exist_ok=True)

            action = change.get("action", "modify")
            if action == "delete":
                if target_file.exists():
                    target_file.unlink()
                    modified.append(norm_rel)
            elif change.get("content") is not None:
                # Direct content replacement or creation
                target_file.write_text(change["content"], encoding="utf-8")
                modified.append(norm_rel)
            elif change.get("target") is not None and change.get("replacement") is not None:
                # Substring replacement in existing file
                if not target_file.exists():
                    raise FileNotFoundError(f"Target file for replacement not found: {rel_path}")
                existing = target_file.read_text(encoding="utf-8")
                target_str = change["target"]
                if target_str not in existing:
                    raise ValueError(f"Target string not found in {rel_path} for scoped replacement.")
                new_content = existing.replace(target_str, change["replacement"], 1)
                target_file.write_text(new_content, encoding="utf-8")
                modified.append(norm_rel)
            else:
                raise ValueError(
                    f"Change for '{rel_path}' must specify either 'content' or both 'target' and 'replacement'."
                )

        return modified

    def validate_git_diff(
        self,
        workspace_path: Path,
        approved_files: List[str]
    ) -> Tuple[str, bool, Optional[str]]:
        """
        Generates git diff and asserts that only approved files were modified.
        Returns: (diff_content, is_valid, error_message)
        """
        # Stage everything to examine diff
        self.execute_sandboxed_command(["git", "add", "-A"], cwd=workspace_path)
        diff_res = self.execute_sandboxed_command(["git", "diff", "--cached"], cwd=workspace_path)
        diff_content = diff_res.get("stdout", "")

        name_res = self.execute_sandboxed_command(["git", "diff", "--cached", "--name-only"], cwd=workspace_path)
        changed_files_raw = name_res.get("stdout", "").strip().splitlines()
        changed_files = [os.path.normpath(f.strip()).replace("\\", "/") for f in changed_files_raw if f.strip()]

        normalized_approved = {os.path.normpath(f).replace("\\", "/") for f in approved_files}

        for cf in changed_files:
            if cf not in normalized_approved:
                err = f"Diff validation failed: File '{cf}' was modified but was NOT approved in the plan."
                return diff_content, False, err

        return diff_content, True, None

    def run_sandbox_tests(
        self,
        workspace_path: Path,
        test_command: Optional[List[str]] = None,
        timeout_seconds: int = 60
    ) -> Dict[str, Any]:
        """
        Runs allowlisted tests in the sandbox.
        Never reports success if verification fails.
        """
        if test_command:
            cmd = test_command
        else:
            has_py_tests = (
                any(workspace_path.rglob("test_*.py"))
                or any(workspace_path.rglob("*_test.py"))
                or (workspace_path / "tests").exists()
            )
            if has_py_tests:
                cmd = ["pytest", "-v"]
            else:
                return {
                    "command": "",
                    "passed": True,
                    "skipped": True,
                    "runner": "none",
                    "returncode": 0,
                    "stdout": "No executable test suite found in sandbox; syntax/diff checks only.",
                    "stderr": "",
                    "duration_ms": 0,
                    "message": "No executable test suite found in sandbox; syntax/diff checks only."
                }
        try:
            if self.is_isolation_ready() and os.path.basename(cmd[0]) in ("pytest", "python", "python3", "npm", "node", "ruff"):
                isolated_cmd = self.build_isolated_container_command(cmd, cwd=workspace_path)
                proc = subprocess.run(
                    isolated_cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=timeout_seconds,
                    shell=False,
                )
                res = {
                    "success": proc.returncode == 0,
                    "returncode": proc.returncode,
                    "stdout": proc.stdout,
                    "stderr": proc.stderr,
                    "duration_ms": 0,
                }
            else:
                res = self.execute_sandboxed_command(cmd, cwd=workspace_path, timeout_seconds=timeout_seconds)
            return {
                "command": " ".join(cmd),
                "passed": res["success"],
                "returncode": res["returncode"],
                "stdout": res["stdout"],
                "stderr": res["stderr"],
                "duration_ms": res["duration_ms"]
            }
        except ExecutionTimeoutError as e:
            return {
                "command": " ".join(cmd),
                "passed": False,
                "returncode": -1,
                "stdout": "",
                "stderr": str(e),
                "duration_ms": timeout_seconds * 1000,
                "error": "TIMEOUT"
            }
        except Exception as e:
            return {
                "command": " ".join(cmd),
                "passed": False,
                "returncode": -1,
                "stdout": "",
                "stderr": str(e),
                "duration_ms": 0,
                "error": str(e)
            }

    def create_commit(
        self,
        workspace_path: Path,
        commit_message: str,
        author_name: str = "AMS-CodeEngineeringAgent",
        author_email: str = "agent@ams.internal"
    ) -> str:
        """
        Creates a git commit on the current branch inside the sandbox workspace.
        Returns the new commit SHA.
        """
        self.execute_sandboxed_command(["git", "config", "user.name", author_name], cwd=workspace_path)
        self.execute_sandboxed_command(["git", "config", "user.email", author_email], cwd=workspace_path)
        self.execute_sandboxed_command(["git", "add", "-A"], cwd=workspace_path)

        # Check if there is anything staged to commit
        status_res = self.execute_sandboxed_command(["git", "status", "--porcelain"], cwd=workspace_path)
        if not status_res["stdout"].strip():
            rev_res = self.execute_sandboxed_command(["git", "rev-parse", "HEAD"], cwd=workspace_path)
            return rev_res["stdout"].strip()

        self.execute_sandboxed_command(["git", "commit", "-m", commit_message], cwd=workspace_path)
        rev_res = self.execute_sandboxed_command(["git", "rev-parse", "HEAD"], cwd=workspace_path)
        commit_sha = rev_res["stdout"].strip()
        logger.info(f"[Sandbox] Created commit {commit_sha[:8]} in workspace {workspace_path}")
        return commit_sha

    def validate_pre_push(
        self,
        workspace_path: Path,
        approved_files: List[str],
        test_command: Optional[List[str]] = None,
        lint_command: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        Enforces Pre-Push Validation rules (Phase 6):
        1. Validates diff against approved scope.
        2. Scans diff for accidental secrets.
        3. Executes sandbox tests.
        4. Runs linting/static checks where configured.
        Raises appropriate exceptions if any check fails.
        """
        diff_text, is_valid, err = self.validate_git_diff(workspace_path, approved_files)
        if not is_valid:
            raise ScopeViolationError(f"Pre-push scope breach: {err}")

        # Secret scanning
        secret_violations = scan_for_accidental_secrets(diff_text)
        if secret_violations:
            violation_types = [v["type"] for v in secret_violations]
            raise SecretLeakPreventedError(
                f"Pre-push security check failed: Accidental secrets detected in diff: {violation_types}"
            )

        # Run tests
        test_res = self.run_sandbox_tests(workspace_path, test_command)
        if not test_res.get("passed"):
            raise VerificationFailureError(
                f"Pre-push verification failed: Tests did not pass: {test_res.get('stderr') or test_res.get('stdout')}"
            )

        # Run linting if requested
        lint_res = None
        if lint_command:
            lint_res = self.run_sandbox_tests(workspace_path, lint_command)
            if not lint_res.get("passed"):
                raise VerificationFailureError(
                    f"Pre-push linting failed: {lint_res.get('stderr') or lint_res.get('stdout')}"
                )

        return {
            "diff_valid": True,
            "secrets_clean": True,
            "diff_content": diff_text,
            "test_results": test_res,
            "lint_results": lint_res
        }

    def push_branch_sandboxed(
        self,
        workspace_path: Path,
        branch_name: str,
        repo_owner: str,
        repo_name: str,
        installation_token: str,
        remote_name: str = "origin"
    ) -> Dict[str, Any]:
        """
        Pushes the approved branch using GitHub App installation access token via an ephemeral
        GIT_ASKPASS helper so credentials never appear in CLI arguments, git config, or logs.
        """
        if not re.match(r"^[a-zA-Z0-9_\-\./]+$", branch_name or "") or ".." in branch_name or branch_name.startswith("-"):
            raise SandboxSecurityError(f"Invalid branch name '{branch_name}'.")
        if not re.match(r"^[a-zA-Z0-9_.-]+$", repo_owner or "") or repo_owner.startswith("-"):
            raise SandboxSecurityError(f"Invalid repository owner '{repo_owner}'.")
        if not re.match(r"^[a-zA-Z0-9_.-]+$", repo_name or "") or repo_name.startswith("-"):
            raise SandboxSecurityError(f"Invalid repository name '{repo_name}'.")
        if not re.match(r"^[a-zA-Z0-9_.-]+$", remote_name or "") or remote_name.startswith("-"):
            raise SandboxSecurityError(f"Invalid remote name '{remote_name}'.")

        clean_url = f"https://github.com/{repo_owner}/{repo_name}.git"

        # Check existing remotes
        remotes_res = self.execute_sandboxed_command(["git", "remote"], cwd=workspace_path)
        remotes = [r.strip() for r in remotes_res.get("stdout", "").splitlines() if r.strip()]

        if remote_name in remotes:
            self.execute_sandboxed_command(["git", "remote", "set-url", remote_name, clean_url], cwd=workspace_path)
        else:
            self.execute_sandboxed_command(["git", "remote", "add", remote_name, clean_url], cwd=workspace_path)

        with tempfile.TemporaryDirectory(prefix="nexus_git_auth_") as auth_dir:
            auth_path = Path(auth_dir)
            tok_file = auth_path / "tok"
            tok_file.write_text(installation_token or "", encoding="utf-8")
            os.chmod(tok_file, 0o600)

            askpass_script = auth_path / "askpass.sh"
            askpass_script.write_text(
                "#!/bin/sh\n"
                'case "$1" in\n'
                '  *Username*) printf "x-access-token\\n" ;;\n'
                f'  *) cat "{tok_file}" ;;\n'
                "esac\n",
                encoding="utf-8",
            )
            os.chmod(askpass_script, 0o700)

            push_res = self.execute_sandboxed_command(
                ["git", "push", "-u", remote_name, f"{branch_name}:{branch_name}"],
                cwd=workspace_path,
                timeout_seconds=60,
                askpass_env={
                    "GIT_TERMINAL_PROMPT": "0",
                    "GIT_ASKPASS": str(askpass_script),
                },
            )
            if not push_res.get("success"):
                raw_err = push_res.get("stderr", "") or ""
                err_msg = raw_err.replace(installation_token, "***MASKED_TOKEN***") if installation_token else raw_err
                raise RuntimeError(f"Git push failed: {err_msg}")

            return {
                "success": True,
                "branch": branch_name,
                "remote": remote_name
            }

    async def execute_code_task(
        self,
        task_id: str,
        tenant_id: str,
        ticket_id: str,
        repo: GitHubRepository,
        approved_plan: Dict[str, Any],
        session: AsyncSession,
        test_command: Optional[List[str]] = None,
        initial_files: Optional[Dict[str, str]] = None
    ) -> CodeExecutionTask:
        """
        Full isolated lifecycle execution of an approved code modification task:
        1. Validates integrity hash & approval status.
        2. Sets up isolated disposable workspace.
        3. Branches to `agentic/{ticket_id}_{plan_hash[:8]}`.
        4. Applies strictly approved changes.
        5. Generates and validates diff against approved scope.
        6. Runs allowlisted tests in the sandbox.
        7. Persists state, diff, test results, and audit events.
        8. Cleans up disposable workspace.
        """
        plan_hash = approved_plan.get("plan_hash")
        if not plan_hash:
            raise ValueError("Approved plan must contain a valid plan_hash.")

        # Re-verify approval status in approval store
        appr_record = approval_store.get_approval(ticket_id)
        if not appr_record or appr_record.get("status") != "APPROVED" or appr_record.get("plan_hash") != plan_hash:
            raise SandboxSecurityError(
                f"Execution denied: Ticket {ticket_id} does not have a verified, active approval matching plan hash {plan_hash[:8]}."
            )

        branch_name = f"agentic/{ticket_id}_{plan_hash[:8]}"
        approved_files = approved_plan.get("modified_files") or approved_plan.get("relevant_files") or []
        changes = approved_plan.get("changes") or approved_plan.get("proposed_changes") or []
        locked_test_command = approved_plan.get("test_command")
        if locked_test_command is not None and test_command is not None and list(test_command) != list(locked_test_command):
            raise SandboxSecurityError(
                "Execution rejected: test_command does not match the approved plan hash."
            )
        effective_test_command = locked_test_command if locked_test_command is not None else test_command

        # Find or create DB task record
        stmt = select(CodeExecutionTask).where(CodeExecutionTask.id == task_id)
        task = (await session.execute(stmt)).scalar_one_or_none()
        if not task:
            task = CodeExecutionTask(
                id=task_id,
                tenant_id=tenant_id,
                ticket_id=ticket_id,
                repository_id=repo.id,
                approval_id=appr_record.get("approval_id"),
                plan_hash=plan_hash,
                branch=branch_name,
                status="RUNNING",
                audit_events=[{
                    "event": "EXECUTION_STARTED",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "plan_hash": plan_hash,
                    "branch": branch_name
                }]
            )
            session.add(task)
        else:
            task.status = "RUNNING"
            task.started_at = datetime.now(timezone.utc)
            task.audit_events = (task.audit_events or []) + [{
                "event": "EXECUTION_STARTED",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "plan_hash": plan_hash
            }]

        await session.commit()

        workspace = None
        try:
            workspace = self.create_workspace(task_id)

            # Populate workspace with initial files if provided (e.g. repo snapshot)
            if initial_files:
                for rel_p, content in initial_files.items():
                    target = workspace / rel_p
                    self.assert_path_within_workspace(target, workspace)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")

            # Initialize git repository and checkout branch off the event loop
            await asyncio.to_thread(self.init_workspace_git, workspace, branch_name)

            # Commit initial files as base commit so diff only captures proposed changes
            await self.execute_sandboxed_command_async(["git", "add", "-A"], cwd=workspace)
            await self.execute_sandboxed_command_async(["git", "commit", "-m", "Initial baseline"], cwd=workspace)

            # Apply only approved code changes
            applied = await asyncio.to_thread(self.apply_approved_patch, workspace, changes, approved_files)
            task.modified_files = applied

            # Validate git diff
            diff_text, diff_valid, diff_err = await asyncio.to_thread(self.validate_git_diff, workspace, approved_files)
            task.diff_content = diff_text

            if not diff_valid:
                raise ScopeViolationError(diff_err)

            # Run tests in sandbox using strictly the hash-locked test command
            test_res = await self.run_tests_async(workspace, effective_test_command)
            task.test_results = test_res

            if test_res.get("skipped"):
                task.audit_events = (task.audit_events or []) + [{
                    "event": "TESTS_SKIPPED_NO_SUITE",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "note": "No runnable test suite in sandbox workspace; only diff/scope checks ran."
                }]

            if not test_res.get("passed"):
                task.status = "FAILED"
                task.error_details = f"Sandbox verification tests failed: {test_res.get('stderr') or test_res.get('stdout')}"
                task.completed_at = datetime.now(timezone.utc)
                task.audit_events = (task.audit_events or []) + [{
                    "event": "TESTS_FAILED",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "returncode": test_res.get("returncode")
                }]
            else:
                # Create commit on dedicated branch
                commit_msg = f"fix({ticket_id}): {approved_plan.get('root_cause', 'Apply approved code changes')[:72]}"
                commit_sha = await asyncio.to_thread(self.create_commit, workspace, commit_msg)
                task.commit_sha = commit_sha
                task.status = "COMPLETED"
                task.completed_at = datetime.now(timezone.utc)
                task.audit_events = (task.audit_events or []) + [{
                    "event": "EXECUTION_SUCCESS",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "modified_count": len(applied),
                    "commit_sha": commit_sha
                }]

        except Exception as e:
            logger.error(f"[Sandbox] Task {task_id} failed: {e}")
            task.status = "FAILED"
            task.error_details = str(e)
            task.completed_at = datetime.now(timezone.utc)
            task.audit_events = (task.audit_events or []) + [{
                "event": "EXECUTION_ERROR",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "error": str(e)
            }]
        finally:
            if workspace:
                self.cleanup_workspace(workspace)
            await session.commit()
            await session.refresh(task)

        return task


sandbox_execution_service = SandboxExecutionService()
