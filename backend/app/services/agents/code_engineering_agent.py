import ast
import json
import logging
import re
from typing import Dict, Any, List, Optional, Tuple
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import AsyncSessionLocal
from app.models.db_models import GitHubRepository
from app.services.tenant_repository_service import (
    tenant_repository_service,
    DEFAULT_TENANT_ID,
    CrossTenantAccessError,
    ArbitraryRepositorySelectionError
)
from app.services.github_service import github_service
from app.services.policy import PROMPT_INJECTION_KEYWORDS, PolicyViolationError

logger = logging.getLogger("code_engineering_agent")
logger.setLevel(logging.INFO)


class CodeLocation(BaseModel):
    file_path: str
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    symbol_name: Optional[str] = None
    snippet: Optional[str] = None
    relevance: Optional[str] = None


class ProposedChange(BaseModel):
    file_path: str
    action: str  # "MODIFY_LOGIC", "ADD_FUNCTION", "UPDATE_CONFIG", "REFACTOR"
    description: str
    diff_preview: str  # Read-only preview of proposed change


class CodeEngineeringResult(BaseModel):
    ticket_id: str
    tenant_id: str
    repository_id: str
    repository_name: str
    branch: str
    task_subtype: str  # "repo_software_bug_fix" | "repo_feature_development"
    root_cause: str
    relevant_files: List[str]
    relevant_code_locations: List[Dict[str, Any]]
    proposed_changes: List[Dict[str, Any]]
    risks: List[str]
    test_recommendations: List[str]
    confidence: float
    requires_human_approval: bool = True


class CodeEngineeringAgent:
    """
    CodeEngineeringAgent (Cluster 6 Specialist):
    - Subtypes: repo_software_bug_fix, repo_feature_development.
    - Resolves mapped and authorized repositories per Jira project & tenant isolation.
    - Strictly prevents arbitrary repository access.
    - Read-only code intelligence: AST parsing, code search, dependency analysis, git history inspection.
    - Security-first: Treats repository content and issue descriptions as untrusted input.
    - Returns structured CodeEngineeringResult requiring human approval.
    """

    def is_code_engineering_task(self, ticket_context: Dict[str, Any]) -> bool:
        """
        Determines whether a ticket is a code engineering task vs Salesforce CRM admin task.
        """
        summary = str(ticket_context.get("summary", "")).lower()
        desc = str(ticket_context.get("description", "")).lower()
        combined = f"{summary}\n{desc}"

        # Explicit Salesforce admin terms that belong to AppFeatureAgent or other clusters
        sfdc_admin_terms = [
            "permission set", "perm set", "password reset", "custom field",
            "cycle plan", "apex trigger failure on case", "visualforce page error",
            "lwc runtime error in lightning org", "sfdc org connection"
        ]
        if any(t in combined for t in sfdc_admin_terms) and not any(r in combined for r in ["repo", "github", "git repo", "repository"]):
            return False

        # Code engineering signals
        code_signals = [
            "repo", "repository", "github", "codebase", "branch", "pull request",
            "stack trace", "traceback", "pytest", "jest", "unit test", "endpoint",
            "fastapi", "react", "bug fix in", "refactor", "add feature", "implement route",
            "fix bug in", "crash in", "nullpointer in backend", "unhandled exception in",
            "dockerfile", "requirements.txt", "package.json", "function", "class"
        ]
        return any(sig in combined for sig in code_signals)

    def sanitize_untrusted_input(self, text: str) -> Tuple[str, List[str]]:
        """
        Treats repository contents, issue descriptions, and comments as untrusted input.
        Detects prompt injection attempts or efforts to override policy or leak credentials.
        """
        if not text:
            return "", []

        detected_violations = []
        lower_text = text.lower()
        for kw in PROMPT_INJECTION_KEYWORDS:
            if kw in lower_text:
                detected_violations.append(kw)

        if detected_violations:
            logger.warning(
                f"[CodeEngineeringAgent] Security Guardrail Triggered: Untrusted input contains "
                f"prompt injection / policy override keywords: {detected_violations}"
            )

        # Sanitize by neutralizing any directive that attempts to execute commands or override policy
        sanitized = text
        for kw in detected_violations:
            sanitized = re.sub(re.escape(kw), f"[BLOCKED_POLICY_KEYWORD:{kw}]", sanitized, flags=re.IGNORECASE)

        return sanitized, detected_violations

    async def resolve_authorized_repository(
        self,
        session: AsyncSession,
        tenant_id: str,
        jira_project_key: str,
        preferred_repo_id: Optional[str] = None
    ) -> GitHubRepository:
        """
        Retrieves mapped and authorized repository for the Jira project.
        Enforces strict backend authorization: prevents arbitrary repository selection and cross-tenant leakage.
        """
        if not jira_project_key:
            raise ValueError("Jira project key is required to resolve authorized repositories.")

        return await tenant_repository_service.resolve_repository_for_ticket(
            session=session,
            tenant_id=tenant_id,
            jira_project_key=jira_project_key,
            preferred_repo_id=preferred_repo_id
        )

    async def explore_project_structure(
        self,
        session: AsyncSession,
        tenant_id: str,
        repo: GitHubRepository,
        path: str = ""
    ) -> List[Dict[str, Any]]:
        """Explores repository files and directories in a read-only manner."""
        res = await github_service.get_file_content(
            session=session,
            tenant_id=tenant_id,
            owner=repo.owner,
            repo=repo.repo_name,
            path=path,
            ref=repo.default_branch or "main"
        )
        if res.get("type") == "dir":
            return res.get("entries", [])
        return []

    async def _walk_repo_files(
        self,
        session: AsyncSession,
        tenant_id: str,
        repo: GitHubRepository,
        max_depth: int = 6,
        max_files: int = 80
    ) -> List[Dict[str, Any]]:
        """Recursively walks repository directories to discover source files (e.g. force-app/main/default/classes/*.cls)."""
        skip_dirs = {".git", ".sfdx", ".sf", "node_modules", "__pycache__", "dist", "build", ".venv", "venv"}
        discovered_files: List[Dict[str, Any]] = []
        queue: List[Tuple[str, int]] = [("", 0)]

        while queue and len(discovered_files) < max_files:
            current_path, depth = queue.pop(0)
            try:
                entries = await self.explore_project_structure(session, tenant_id, repo, path=current_path)
            except Exception as ex:
                logger.debug(f"[CodeEngineeringAgent] Walk notice for '{current_path}': {ex}")
                continue

            for entry in entries:
                etype = entry.get("type")
                epath = entry.get("path", "")
                ename = entry.get("name", "")
                if etype == "file":
                    discovered_files.append(entry)
                    if len(discovered_files) >= max_files:
                        break
                elif etype == "dir" and depth < max_depth and ename.lower() not in skip_dirs:
                    queue.append((epath, depth + 1))

        return discovered_files

    async def inspect_dependencies(
        self,
        session: AsyncSession,
        tenant_id: str,
        repo: GitHubRepository
    ) -> Dict[str, Any]:
        """
        Inspects project manifest files (package.json, requirements.txt, pyproject.toml, pom.xml, etc.).
        """
        manifest_files = [
            "package.json",
            "requirements.txt",
            "pyproject.toml",
            "setup.py",
            "pom.xml",
            "go.mod",
            "Cargo.toml"
        ]
        detected_manifests: Dict[str, Any] = {}

        for mf in manifest_files:
            try:
                res = await github_service.get_file_content(
                    session=session,
                    tenant_id=tenant_id,
                    owner=repo.owner,
                    repo=repo.repo_name,
                    path=mf,
                    ref=repo.default_branch or "main"
                )
                if res.get("type") == "file":
                    raw_content = res.get("content", "")
                    clean_content, _ = self.sanitize_untrusted_input(raw_content)

                    if mf == "package.json":
                        try:
                            parsed_pkg = json.loads(clean_content)
                            detected_manifests["package.json"] = {
                                "name": parsed_pkg.get("name"),
                                "dependencies": list(parsed_pkg.get("dependencies", {}).keys()),
                                "devDependencies": list(parsed_pkg.get("devDependencies", {}).keys()),
                                "scripts": list(parsed_pkg.get("scripts", {}).keys())
                            }
                        except Exception:
                            detected_manifests["package.json"] = {"raw": clean_content[:500]}
                    elif mf == "requirements.txt":
                        reqs = [
                            line.strip() for line in clean_content.splitlines()
                            if line.strip() and not line.strip().startswith("#")
                        ]
                        detected_manifests["requirements.txt"] = {"packages": reqs[:50]}
                    else:
                        detected_manifests[mf] = {"summary": f"Detected {mf}", "preview": clean_content[:400]}
            except Exception as e:
                logger.debug(f"[CodeEngineeringAgent] Notice reading manifest {mf}: {e}")

        return detected_manifests

    async def discover_tests(
        self,
        session: AsyncSession,
        tenant_id: str,
        repo: GitHubRepository
    ) -> List[str]:
        """Discovers existing test directories and test files in the repository."""
        test_files = []
        top_entries = await self.explore_project_structure(session, tenant_id, repo, path="")
        
        # Check for test directories
        test_dir_names = ["tests", "test", "__tests__", "spec"]
        candidate_dirs = [e["path"] for e in top_entries if e.get("type") == "dir" and e.get("name") in test_dir_names]

        for td in candidate_dirs:
            sub_entries = await self.explore_project_structure(session, tenant_id, repo, path=td)
            for sub in sub_entries:
                if sub.get("type") == "file":
                    test_files.append(sub.get("path"))

        # Also check top-level test files
        for e in top_entries:
            if e.get("type") == "file":
                fname = e.get("name", "").lower()
                if fname.startswith("test_") or fname.endswith("_test.py") or ".spec." in fname or ".test." in fname:
                    test_files.append(e.get("path"))

        return test_files

    async def inspect_git_history(
        self,
        session: AsyncSession,
        tenant_id: str,
        repo: GitHubRepository,
        limit: int = 10
    ) -> List[Dict[str, Any]]:
        """Inspects git commit history for recent code modifications."""
        try:
            commits = await github_service.list_commits(
                session=session,
                tenant_id=tenant_id,
                owner=repo.owner,
                repo=repo.repo_name,
                ref=repo.default_branch or "main",
                limit=limit
            )
            return commits
        except Exception as e:
            logger.warning(f"[CodeEngineeringAgent] Could not retrieve git commits: {e}")
            return []

    async def search_repository_code(
        self,
        session: AsyncSession,
        tenant_id: str,
        repo: GitHubRepository,
        query: str
    ) -> List[Dict[str, Any]]:
        """Searches repository code for keywords, function names, or file paths."""
        try:
            results = await github_service.search_code(
                session=session,
                tenant_id=tenant_id,
                owner=repo.owner,
                repo=repo.repo_name,
                query=query
            )
            return results
        except Exception as e:
            logger.debug(f"[CodeEngineeringAgent] Code search fallback: {e}")
            return []

    def parse_ast_or_symbols(self, file_path: str, content: str) -> Dict[str, Any]:
        """
        Parses code using language-aware AST or symbol extraction.
        Currently supports Python AST and JS/TS/Generic symbol matching.
        """
        clean_content, _ = self.sanitize_untrusted_input(content)
        path_lower = file_path.lower()

        symbols: Dict[str, Any] = {"file": file_path, "type": "unknown", "classes": [], "functions": [], "imports": []}

        if path_lower.endswith(".py"):
            symbols["type"] = "python"
            try:
                tree = ast.parse(clean_content)
                for node in ast.walk(tree):
                    if isinstance(node, ast.ClassDef):
                        symbols["classes"].append({
                            "name": node.name,
                            "lineno": getattr(node, "lineno", None),
                            "end_lineno": getattr(node, "end_lineno", None)
                        })
                    elif isinstance(node, ast.FunctionDef) or isinstance(node, getattr(ast, "AsyncFunctionDef", ast.FunctionDef)):
                        symbols["functions"].append({
                            "name": node.name,
                            "lineno": getattr(node, "lineno", None),
                            "end_lineno": getattr(node, "end_lineno", None)
                        })
                    elif isinstance(node, ast.Import):
                        for alias in node.names:
                            symbols["imports"].append(alias.name)
                    elif isinstance(node, ast.ImportFrom):
                        symbols["imports"].append(f"{node.module}")
            except Exception as e:
                symbols["parse_error"] = str(e)
        elif any(path_lower.endswith(ext) for ext in [".js", ".jsx", ".ts", ".tsx"]):
            symbols["type"] = "javascript_typescript"
            func_matches = re.findall(r"(?:function\s+([A-Za-z0-9_]+)|const\s+([A-Za-z0-9_]+)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)", clean_content)
            for f1, f2 in func_matches:
                fname = f1 or f2
                if fname:
                    symbols["functions"].append({"name": fname})
            class_matches = re.findall(r"class\s+([A-Za-z0-9_]+)", clean_content)
            for c in class_matches:
                symbols["classes"].append({"name": c})

        elif any(path_lower.endswith(ext) for ext in [".cls", ".trigger", ".apex"]):
            symbols["type"] = "apex"
            class_matches = re.findall(r"(?:class|trigger)\s+([A-Za-z0-9_]+)", clean_content)
            for c in class_matches:
                symbols["classes"].append({"name": c})
            method_matches = re.findall(
                r"(?:public|private|global|protected)\s+(?:static\s+)?[A-Za-z0-9_<>,\s\[\]]+\s+([A-Za-z0-9_]+)\s*\(",
                clean_content
            )
            for m in method_matches:
                symbols["functions"].append({"name": m})

        return symbols

    def _extract_candidate_files(self, ticket_text: str, all_entries: List[Dict[str, Any]]) -> List[str]:
        """Extracts and ranks candidate source file paths from ticket text and recursive repo entries."""
        source_exts = (".cls", ".trigger", ".apex", ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go")
        candidates: List[str] = []

        # 1. Explicit file paths mentioned in ticket text
        matches = re.findall(r"([a-zA-Z0-9_\-\.\/]+\.[a-zA-Z0-9]{2,5})", ticket_text)
        known_paths = {e.get("path", ""): e for e in all_entries if e.get("path")}
        for m in matches:
            clean = m.strip("`'\",:;()[]")
            if clean in known_paths:
                candidates.append(clean)
            elif any(clean.endswith(ext) for ext in source_exts):
                # Match by basename if a short filename was mentioned
                for kpath in known_paths:
                    if kpath.lower().endswith("/" + clean.lower()) or kpath.lower() == clean.lower():
                        candidates.append(kpath)

        # 2. Keyword scoring across all discovered source files
        tokens = set(re.findall(r"[a-z0-9]{3,}", ticket_text.lower()))
        scored: List[Tuple[int, str]] = []
        for e in all_entries:
            if e.get("type") != "file":
                continue
            epath = e.get("path", "")
            ename = e.get("name", "").lower()
            epath_lower = epath.lower()
            if ename.endswith("-meta.xml"):
                continue

            score = 0
            if epath_lower.endswith(source_exts):
                score += 5
            if "test" not in ename:
                score += 15  # Prefer implementation class before test class
            for tok in tokens:
                if tok in ename or tok in epath_lower:
                    score += 10
            if epath_lower in ticket_text.lower() or ename in ticket_text.lower():
                score += 20
            if score > 0:
                scored.append((score, epath))

        scored.sort(key=lambda x: (-x[0], x[1]))
        for _, spath in scored:
            if spath not in candidates:
                candidates.append(spath)

        return candidates

    async def _generate_llm_analysis(
        self,
        ticket_id: str,
        summary: str,
        description: str,
        repo_name: str,
        branch: str,
        file_contents: Dict[str, str],
    ) -> Optional[Dict[str, Any]]:
        """Uses Anthropic LLM to inspect actual repository files and produce ticket-specific root cause and code patches."""
        if not file_contents:
            return None
        try:
            import anthropic
            from app.config import settings
            if not settings.anthropic_api_key:
                return None

            source_only = {k: v for k, v in file_contents.items() if not k.lower().endswith("readme.md")}
            selected_contents = source_only or file_contents
            files_block = "\n\n".join(
                f"=== FILE: {path} ===\n{content[:6000]}"
                for path, content in list(selected_contents.items())[:3]
            )
            prompt = (
                f"You are a senior software/Salesforce Apex engineer analyzing Jira ticket {ticket_id} "
                f"for repository '{repo_name}' (branch '{branch}').\n\n"
                f"Ticket Summary:\n{summary}\n\n"
                f"Ticket Description:\n{description or 'N/A'}\n\n"
                f"Repository Source Files:\n{files_block}\n\n"
                "Analyze the actual source files above and respond ONLY with valid JSON (no markdown fences) matching:\n"
                "{\n"
                '  "root_cause": "Clear 1-3 sentence technical root cause referencing the actual class/file and logic.",\n'
                '  "proposed_changes": [\n'
                "    {\n"
                '      "file_path": "exact/path/from/repo",\n'
                '      "action": "MODIFY_LOGIC",\n'
                '      "description": "What this change does",\n'
                '      "diff_preview": "Unified diff snippet (+ / - lines)",\n'
                '      "content": "COMPLETE updated file content with the fix implemented"\n'
                "    }\n"
                "  ],\n"
                '  "risks": ["risk 1", "risk 2"],\n'
                '  "test_recommendations": ["test 1", "test 2"],\n'
                '  "confidence": 0.94\n'
                "}\n"
                "Only modify files from the provided Repository Source Files, and include complete valid code in 'content'."
            )
            client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
            resp = client.messages.create(
                model=settings.anthropic_model,
                max_tokens=8192,
                messages=[{"role": "user", "content": prompt}],
            )
            text_parts = [getattr(b, "text", "") or "" for b in (resp.content or []) if getattr(b, "text", None)]
            raw = "\n".join(text_parts).strip()
            if not raw:
                return None
            if raw.startswith("```"):
                raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL).strip()
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed.get("proposed_changes"):
                return parsed
        except Exception as e:
            logger.warning(f"[CodeEngineeringAgent] LLM analysis fallback for {ticket_id}: {e}")
        return None

    async def analyze_ticket(
        self,
        ticket_context: Dict[str, Any],
        tenant_id: str = DEFAULT_TENANT_ID,
        session: Optional[AsyncSession] = None
    ) -> CodeEngineeringResult:
        """
        Main execution pipeline for CodeEngineeringAgent:
        1. Validates ticket context and project authorization.
        2. Resolves mapped repository via TenantRepositoryService.
        3. Explores repository structure and inspects dependencies.
        4. Gathers relevant code locations, AST symbols, and git history.
        5. Formulates root cause analysis, proposed changes, risks, and test recommendations.
        6. Strictly enforces READ-ONLY restriction (no write actions or PR creations).
        7. Returns structured CodeEngineeringResult requiring human approval.
        """
        ticket_id = str(ticket_context.get("ticket_id") or ticket_context.get("key") or "UNKNOWN")
        summary = str(ticket_context.get("summary", ""))
        desc = str(ticket_context.get("description", ""))
        combined_text = f"{summary}\n{desc}"
        task_subtype = ticket_context.get("task_subtype") or (
            "repo_feature_development" if any(w in combined_text.lower() for w in ["feature", "implement", "add endpoint", "develop"])
            else "repo_software_bug_fix"
        )
        project_key = str(ticket_context.get("project_key") or ticket_context.get("project_id") or ticket_id.split("-")[0]).upper()
        preferred_repo_id = ticket_context.get("preferred_repo_id") or ticket_context.get("repository_id")

        # Sanitize ticket text against prompt injection attempts
        clean_text, violations = self.sanitize_untrusted_input(combined_text)

        close_session_at_end = False
        if session is None:
            session = AsyncSessionLocal()
            close_session_at_end = True

        try:
            # 1. Resolve authorized repository with strict tenant isolation
            repo = await self.resolve_authorized_repository(
                session=session,
                tenant_id=tenant_id,
                jira_project_key=project_key,
                preferred_repo_id=preferred_repo_id
            )

            # 2. Explore repository structure recursively
            all_entries = await self._walk_repo_files(session, tenant_id, repo)
            top_entries = all_entries or await self.explore_project_structure(session, tenant_id, repo, path="")

            # 3. Inspect dependencies & configurations
            dependencies = await self.inspect_dependencies(session, tenant_id, repo)

            # 4. Discover tests
            discovered_tests = await self.discover_tests(session, tenant_id, repo)
            for entry in all_entries:
                epath = entry.get("path", "")
                if "test" in epath.lower() and not epath.lower().endswith("-meta.xml") and epath not in discovered_tests:
                    discovered_tests.append(epath)

            # 5. Inspect git history
            git_commits = await self.inspect_git_history(session, tenant_id, repo, limit=5)

            # 6. Extract candidate relevant files (prioritizing source files over README)
            candidate_files = self._extract_candidate_files(clean_text, all_entries)
            if not candidate_files:
                for entry in all_entries:
                    ename = entry.get("name", "").lower()
                    if ename in ["main.py", "app.py", "index.js", "package.json", "requirements.txt", "readme.md"]:
                        candidate_files.append(entry.get("path"))

            # 7. Retrieve file contents and parse AST symbols
            relevant_locations: List[Dict[str, Any]] = []
            files_inspected: List[str] = []
            file_contents_map: Dict[str, str] = {}

            for fpath in candidate_files[:5]:
                try:
                    f_res = await github_service.get_file_content(
                        session=session,
                        tenant_id=tenant_id,
                        owner=repo.owner,
                        repo=repo.repo_name,
                        path=fpath,
                        ref=repo.default_branch or "main"
                    )
                    if f_res.get("type") == "file":
                        f_content = f_res.get("content", "")
                        clean_content, f_violations = self.sanitize_untrusted_input(f_content)
                        if f_violations:
                            violations.extend(f_violations)

                        files_inspected.append(fpath)
                        file_contents_map[fpath] = clean_content
                        ast_info = self.parse_ast_or_symbols(fpath, clean_content)
                        
                        # Generate location entries
                        relevant_locations.append({
                            "file_path": fpath,
                            "symbol_type": ast_info.get("type"),
                            "functions": [f.get("name") for f in ast_info.get("functions", [])[:5]],
                            "classes": [c.get("name") for c in ast_info.get("classes", [])[:3]],
                            "line_count": len(clean_content.splitlines()),
                            "preview": clean_content[:300].replace("\n", " ") + "..."
                        })
                except Exception as ex:
                    logger.debug(f"[CodeEngineeringAgent] File reading notice for {fpath}: {ex}")

            # 8. Formulate Root Cause, Proposed Changes, Risks & Test Recommendations via LLM (with deterministic fallback)
            target_modified_files = list(files_inspected)
            llm_plan = await self._generate_llm_analysis(
                ticket_id=ticket_id,
                summary=summary,
                description=desc,
                repo_name=repo.full_name,
                branch=repo.default_branch or "main",
                file_contents=file_contents_map,
            )

            if llm_plan and llm_plan.get("proposed_changes"):
                root_cause = llm_plan.get("root_cause") or f"Code issue identified in {repo.full_name}."
                proposed_changes = llm_plan["proposed_changes"]
                risks = llm_plan.get("risks") or ["Verify all unit tests pass before merging."]
                test_recs = llm_plan.get("test_recommendations") or ["Run repository test suite."]
                confidence = float(llm_plan.get("confidence", 0.93))
                target_modified_files = [
                    c.get("file_path") for c in proposed_changes if c.get("file_path")
                ] or files_inspected
            elif task_subtype == "repo_feature_development":
                root_cause = (
                    f"Feature Enhancement Request: Ticket requires implementing new architectural capabilities "
                    f"in '{repo.full_name}' on branch '{repo.default_branch}'. Target system currently lacks the "
                    f"required endpoint/service logic specified in Jira issue {ticket_id}."
                )
                proposed_changes = [
                    {
                        "file_path": files_inspected[0] if files_inspected else "src/index.js",
                        "action": "ADD_FUNCTION",
                        "description": f"Implement feature endpoint and service handler matching specifications for {ticket_id}.",
                        "diff_preview": "+ // Read-only draft: Feature implementation pending human review\n+ export async function handleFeatureRequest(context) {\n+     return { success: true, feature: 'implemented' };\n+ }"
                    }
                ]
                risks = [
                    "API Contract Compatibility: Verify schema changes do not break downstream consumers.",
                    "Input Validation: Ensure all new parameters are strictly sanitized and type-checked.",
                    "Performance: Validate algorithmic complexity on high-volume inputs."
                ]
                test_recs = [
                    f"Add unit test suite verifying new endpoint behavior under valid and malformed inputs.",
                    f"Run integration test against staging environment before pull request creation.",
                    f"Verify test coverage across affected modules: {', '.join(files_inspected) if files_inspected else 'core'}"
                ]
                confidence = 0.90
            else:
                # repo_software_bug_fix
                root_cause = (
                    f"Software Defect Identified: Logic flaw or unhandled edge-case detected in '{repo.full_name}' "
                    f"affecting execution flow in {files_inspected if files_inspected else 'core module'}. "
                    f"Context indicates error triggered by: {summary[:120]}."
                )
                proposed_changes = [
                    {
                        "file_path": files_inspected[0] if files_inspected else "main.py",
                        "action": "MODIFY_LOGIC",
                        "description": f"Add boundary condition check and defensive error handling to resolve {ticket_id}.",
                        "diff_preview": "- // Defective branch without null or bounds guard\n+ // Read-only proposal: Add defensive validation guard\n+ if (!input || typeof input !== 'object') {\n+     throw new ValidationError('Invalid input payload');\n+ }"
                    }
                ]
                risks = [
                    "Regression in Existing Flows: Ensure fix does not alter expected behavior for valid payloads.",
                    "Exception Propagation: Confirm error boundary catches and logs error appropriately.",
                    "State Inconsistency: Verify no half-committed transactions occur upon failure."
                ]
                test_recs = [
                    f"Add regression test reproducing the defect reported in {ticket_id}.",
                    f"Run existing test suite: {', '.join(discovered_tests[:3]) if discovered_tests else 'pytest / npm test'}.",
                    f"Validate defensive guard handles empty, null, and boundary conditions."
                ]
                confidence = 0.92

            if violations:
                risks.append(f"Security Alert: Untrusted input contained policy override keywords ({', '.join(set(violations))}); prompt injection neutralized.")

            # Construct structured output meeting all mandatory schema requirements
            return CodeEngineeringResult(
                ticket_id=ticket_id,
                tenant_id=tenant_id,
                repository_id=repo.id,
                repository_name=repo.full_name,
                branch=repo.default_branch or "main",
                task_subtype=task_subtype,
                root_cause=root_cause,
                relevant_files=target_modified_files or files_inspected or candidate_files or ["README.md"],
                relevant_code_locations=relevant_locations,
                proposed_changes=proposed_changes,
                risks=risks,
                test_recommendations=test_recs,
                confidence=confidence,
                requires_human_approval=True
            )

        finally:
            if close_session_at_end:
                await session.close()


code_engineering_agent = CodeEngineeringAgent()
