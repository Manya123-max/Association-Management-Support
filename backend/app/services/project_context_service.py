import os
import json
import logging
from typing import Dict, Any, Optional, List
from pathlib import Path

logger = logging.getLogger("project_context_service")
logger.setLevel(logging.INFO)

class ProjectContextService:
    """
    Multi-Tenant Project Context & Partitioning Engine:
    Maintains strict boundary isolation between different projects/Salesforce orgs.
    Loads project configs, SOPs, custom schemas, security guardrails, and isolated SFDC clients.
    """

    def __init__(self, projects_root_dir: Optional[str] = None):
        if projects_root_dir is None:
            # Default to backend/projects directory relative to backend app
            base_dir = Path(__file__).resolve().parent.parent.parent
            self.projects_dir = base_dir / "projects"
        else:
            self.projects_dir = Path(projects_root_dir)

        self._projects_cache: Dict[str, Dict[str, Any]] = {}
        self._jira_key_mapping: Dict[str, str] = {}
        self.reload_projects()

    def reload_projects(self) -> None:
        """Scan projects folder and load project_config.json files."""
        self._projects_cache.clear()
        self._jira_key_mapping.clear()

        if not self.projects_dir.exists():
            logger.warning(f"Projects directory {self.projects_dir} does not exist. Creating...")
            self.projects_dir.mkdir(parents=True, exist_ok=True)
            return

        for project_folder in self.projects_dir.iterdir():
            if project_folder.is_dir():
                config_file = project_folder / "project_config.json"
                if config_file.exists():
                    try:
                        with open(config_file, "r", encoding="utf-8") as f:
                            config_data = json.load(f)
                            project_id = config_data.get("project_id", project_folder.name)
                            jira_key = config_data.get("jira_project_key", "").upper()

                            self._projects_cache[project_id] = config_data
                            if jira_key:
                                self._jira_key_mapping[jira_key] = project_id
                            logger.info(f"Loaded project context: {project_id} (Jira Key: {jira_key})")
                    except Exception as e:
                        logger.error(f"Failed to load project config from {config_file}: {e}")

    def resolve_project_id(self, key_or_id: str) -> str:
        """
        Resolves a Jira issue key (e.g. 'ALPHA-1042' -> 'Project_Alpha') 
        or project key to a valid project_id.
        """
        if not key_or_id:
            return "Project_Alpha"

        clean_str = key_or_id.strip().upper()
        # If passed an issue key like 'ALPHA-123', extract project prefix
        if "-" in clean_str:
            clean_str = clean_str.split("-")[0]

        # Check direct match in project_id
        for pid in self._projects_cache.keys():
            if pid.upper() == clean_str:
                return pid

        # Check Jira key mapping
        if clean_str in self._jira_key_mapping:
            return self._jira_key_mapping[clean_str]

        # Fallback to first available project or default
        if self._projects_cache:
            return list(self._projects_cache.keys())[0]
        return "Project_Alpha"

    def get_project_config(self, project_id_or_key: str) -> Dict[str, Any]:
        """Returns the isolated configuration dict for the specified project."""
        project_id = self.resolve_project_id(project_id_or_key)
        if project_id in self._projects_cache:
            return self._projects_cache[project_id]

        logger.warning(f"Project config for '{project_id_or_key}' not found. Returning default fallback.")
        return {
            "project_id": "Project_Alpha",
            "jira_project_key": "ALPHA",
            "project_name": "Default Core Project",
            "salesforce_org": {"instance_url": "", "api_version": "59.0", "sandbox_mode": True},
            "security_policies": {"password_min_length": 8, "require_approval_for_ddl": True},
            "licenses": {"total_user_licenses": 50, "allocated_user_licenses": 35},
            "vector_namespace": "project_alpha_kb"
        }

    def get_project_sops(self, project_id_or_key: str) -> List[Dict[str, Any]]:
        """Loads project-specific Standard Operating Procedures (SOPs)."""
        project_id = self.resolve_project_id(project_id_or_key)
        sops_file = self.projects_dir / project_id / "sops" / "default_sops.json"
        if sops_file.exists():
            try:
                with open(sops_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data.get("sops", [])
            except Exception as e:
                logger.error(f"Error reading SOPs file {sops_file}: {e}")
        return []

    def get_security_policy(self, project_id_or_key: str) -> Dict[str, Any]:
        """Returns the project's security policy guardrail limits."""
        config = self.get_project_config(project_id_or_key)
        return config.get("security_policies", {})

    def list_available_projects(self) -> List[Dict[str, str]]:
        """Returns a list of all loaded project IDs and names."""
        return [
            {
                "project_id": pid,
                "jira_project_key": cfg.get("jira_project_key", ""),
                "project_name": cfg.get("project_name", pid)
            }
            for pid, cfg in self._projects_cache.items()
        ]

# Global Singleton Instance
project_context_service = ProjectContextService()
